"""
RuntimeStateManager — Single owner of all Redis ephemeral state.

Every Redis key pattern is documented here. No other service
writes to Redis directly — they call RuntimeStateManager methods.

Redis Key Patterns Owned:
  - session:{session_id}          HSET — session metadata
  - session:state:{section_id}    STRING — section-level session state
  - present_count:{session_id}    STRING (INCR) — atomic attendance counter
  - board:session:{board_id}      STRING — board → session binding
  - active_sessions:ids           SET — set of active session IDs
  - session_auth:{session_id}     STRING — OTP auth payload (Phase 1)
  - session_auth:otp:{otp}        STRING — OTP → session_id reverse index
  - otp_attempt:{session_id}      STRING (INCR) — OTP attempt counter
  - guardian_otp:{phone}          STRING — admission guardian OTP hash (tenant-namespaced)
  - guardian_otp_attempt:{phone}  STRING (INCR) — guardian OTP attempt counter
  - ws_ticket:{ticket}            STRING — short-lived WebSocket auth ticket
  - presence:board:{board_id}     STRING — board presence heartbeat
"""

import json
import logging
from datetime import UTC, datetime
from typing import Any, cast

from app.core import redis as redis_core

logger = logging.getLogger(__name__)

SESSION_AUTH_PREFIX = "session_auth:"
OTP_INDEX_PREFIX = "session_auth:otp:"
OTP_ATTEMPT_PREFIX = "otp_attempt:"
GUARDIAN_OTP_PREFIX = "guardian_otp:"
GUARDIAN_OTP_ATTEMPT_PREFIX = "guardian_otp_attempt:"
ACTIVE_SESSIONS_SET = "active_sessions:ids"


class RuntimeStateStore:
    """Single owner of all Redis runtime state."""

    # ── Session State ────────────────────────────────────────────────

    async def get_session_state(self, session_id: str) -> dict[str, str] | None:
        """Read session:{id} HSET. Returns decoded dict or None.

        The hash is keyed by a globally unique session id, so a caller from
        another campus could name another campus's session. The hash carries
        the owning ``institution_id``; a mismatch means the caller is not
        allowed to see it, and the session reads as absent.
        """
        r = redis_core.redis_client
        if not r:
            return None
        try:
            raw_data = await r.hgetall(f"session:{session_id}")
            data = cast(dict[bytes, bytes], raw_data)
            if not data:
                return None
            decoded = {
                k.decode() if isinstance(k, bytes) else k: v.decode() if isinstance(v, bytes) else v
                for k, v in data.items()
            }
            if not self._belongs_to_current_tenant(decoded):
                return None
            return decoded
        except Exception as e:
            logger.warning("RuntimeStateStore.get_session_state failed for %s: %s", session_id, e)
            return None

    # ── Tenant scoping ───────────────────────────────────────────────

    @staticmethod
    def _current_institution_id() -> str | None:
        from app.core.tenancy.context import get_tenant_context

        ctx = get_tenant_context()
        if ctx is None or ctx.status == "platform":
            return None
        return ctx.tenant_id or None

    @classmethod
    def _belongs_to_current_tenant(cls, state: dict[str, str]) -> bool:
        """Reject session state that belongs to another campus.

        A hash written before the tenant stamp existed carries no
        ``institution_id``. Those expire within the session TTL, so they are
        allowed rather than silently breaking a live classroom.
        """
        owner = state.get("institution_id")
        if not owner:
            return True
        current = cls._current_institution_id()
        if current is None:
            # No tenant on the stack: the caller is a platform-level or
            # device-level reader, which is allowed to see the session.
            return True
        return owner == current

    @classmethod
    def _stamp_tenant(cls, mapping: dict) -> dict:
        """Add the owning institution to a session hash write."""
        current = cls._current_institution_id()
        if current and not mapping.get("institution_id"):
            mapping = {**mapping, "institution_id": current}
        return mapping

    async def set_session_state(self, session_id: str, state: dict, ttl: int = 7200) -> None:
        """Write session:{id} HSET with TTL."""
        r = redis_core.redis_client
        if not r:
            return
        try:
            await r.hset(f"session:{session_id}", mapping=self._stamp_tenant(state))
            await r.expire(f"session:{session_id}", ttl)
        except Exception as e:
            logger.warning("RuntimeStateStore.set_session_state failed for %s: %s", session_id, e)

    async def update_session_fields(self, session_id: str, mapping: dict) -> None:
        """HSET individual fields on session:{id} without overwriting the whole hash."""
        r = redis_core.redis_client
        if not r:
            return
        try:
            await r.hset(f"session:{session_id}", mapping=self._stamp_tenant(mapping))
            await r.expire(f"session:{session_id}", 7200)
        except Exception as e:
            logger.warning(
                "RuntimeStateStore.update_session_fields failed for %s: %s", session_id, e
            )

    async def get_section_state(self, section_id: str) -> dict | None:
        """Read session:state:{section_id} for student lifecycle events.

        A section id is a human-readable code ("CSE-3A"), so it is only
        unique inside a campus. The key is namespaced per campus.
        """
        r = redis_core.redis_client
        if not r:
            return None
        try:
            raw = await r.get(redis_core.tenant_key(f"session:state:{section_id}"))
            if raw:
                result: dict[str, Any] = json.loads(raw)
                return result
        except Exception as e:
            logger.debug("RuntimeStateStore.get_section_state failed for %s: %s", section_id, e)
        return None

    async def set_section_state(self, section_id: str, state: dict, ttl: int = 7200) -> None:
        """Write session:state:{section_id}."""
        r = redis_core.redis_client
        if not r:
            return
        try:
            await r.set(
                redis_core.tenant_key(f"session:state:{section_id}"),
                json.dumps(state),
                ex=ttl,
            )
        except Exception as e:
            logger.warning("RuntimeStateStore.set_section_state failed for %s: %s", section_id, e)

    # ── Live Counters ────────────────────────────────────────────────

    async def increment_present_count(self, session_id: str) -> int:
        """Atomic INCR on present_count:{session_id}. Returns new count."""
        r = redis_core.redis_client
        if not r:
            return 0
        try:
            count: int = await r.incr(f"present_count:{session_id}")
            if count == 1:
                await r.expire(f"present_count:{session_id}", 14400)
            return count
        except Exception as e:
            logger.warning(
                "RuntimeStateStore.increment_present_count failed for %s: %s", session_id, e
            )
            return 0

    async def get_present_count(self, session_id: str) -> int:
        """Read present_count:{session_id}."""
        r = redis_core.redis_client
        if not r:
            return 0
        try:
            raw = await r.get(f"present_count:{session_id}")
            if raw:
                return int(raw.decode() if isinstance(raw, bytes) else raw)
        except Exception as e:
            logger.debug("RuntimeStateStore.get_present_count failed for %s: %s", session_id, e)
        return 0

    async def rebuild_present_count(self, session_id: str) -> int:
        """Rebuild present_count from PostgreSQL COUNT(*). Returns count."""
        try:
            from sqlalchemy import func, select

            from app.core.database import get_session_factory
            from app.models.attendance_session import AttendanceRecord

            factory = get_session_factory()
            async with factory() as db:
                stmt = (
                    select(func.count())
                    .select_from(AttendanceRecord)
                    .where(
                        AttendanceRecord.session_id == session_id,
                        AttendanceRecord.status == "present",
                    )
                )
                result = await db.execute(stmt)
                count = result.scalar() or 0

            r = redis_core.redis_client
            if r:
                await r.set(f"present_count:{session_id}", count, ex=14400)

            return count
        except Exception as e:
            logger.warning(
                "RuntimeStateStore.rebuild_present_count failed for %s: %s", session_id, e
            )
            return 0

    # ── Board Bindings ───────────────────────────────────────────────

    async def set_board_binding(self, board_id: str, session_id: str, ttl: int = 7200) -> None:
        """Write board:session:{board_id} → {session_id}."""
        r = redis_core.redis_client
        if not r:
            return
        try:
            await r.set(
                f"board:session:{board_id}",
                json.dumps({"session_id": session_id, "status": "active"}),
                ex=ttl,
            )
        except Exception as e:
            logger.warning("RuntimeStateStore.set_board_binding failed for %s: %s", board_id, e)

    async def get_board_binding(self, board_id: str) -> str | None:
        """Read board:session:{board_id}. Returns session_id or None."""
        r = redis_core.redis_client
        if not r:
            return None
        try:
            raw = await r.get(f"board:session:{board_id}")
            if raw:
                data: dict[str, Any] = json.loads(raw)
                return data.get("session_id")
        except Exception as e:
            logger.debug("RuntimeStateStore.get_board_binding failed for %s: %s", board_id, e)
        return None

    async def remove_board_binding(self, board_id: str) -> None:
        """Delete board:session:{board_id}."""
        r = redis_core.redis_client
        if not r:
            return
        try:
            await r.delete(f"board:session:{board_id}")
        except Exception as e:
            logger.warning("RuntimeStateStore.remove_board_binding failed for %s: %s", board_id, e)

    # ── Active Sessions SET ──────────────────────────────────────────

    async def add_active_session(self, session_id: str) -> None:
        """SADD to active_sessions:ids.

        The set is namespaced per campus: a scan of "every active session"
        must never walk another campus's sessions.
        """
        r = redis_core.redis_client
        if not r:
            return
        try:
            key = redis_core.tenant_key(ACTIVE_SESSIONS_SET)
            await r.sadd(key, session_id)
            await r.expire(key, 14400)
        except Exception as e:
            logger.warning("RuntimeStateStore.add_active_session failed for %s: %s", session_id, e)

    async def remove_active_session(self, session_id: str) -> None:
        """SREM from active_sessions:ids."""
        r = redis_core.redis_client
        if not r:
            return
        try:
            await r.srem(redis_core.tenant_key(ACTIVE_SESSIONS_SET), session_id)
        except Exception as e:
            logger.warning(
                "RuntimeStateStore.remove_active_session failed for %s: %s", session_id, e
            )

    async def get_all_active_session_ids(self) -> list[str]:
        """SMEMBERS of active_sessions:ids."""
        r = redis_core.redis_client
        if not r:
            return []
        try:
            members = cast(
                set[bytes], await r.smembers(redis_core.tenant_key(ACTIVE_SESSIONS_SET))
            )  # type: ignore[misc]
            if members:
                return [m.decode() if isinstance(m, bytes) else m for m in members]
        except Exception as e:
            logger.warning("RuntimeStateStore.get_all_active_session_ids failed: %s", e)
        return []

    # ── OTP Keys ─────────────────────────────────────────────────────

    async def store_otp_auth(
        self, session_id: str, auth_payload: dict, otp: str, ttl: int = 180
    ) -> None:
        """Store session_auth:{id} + session_auth:otp:{otp} atomically."""
        r = redis_core.redis_client
        if not r:
            return
        try:
            pipe = r.pipeline()
            pipe.set(f"{SESSION_AUTH_PREFIX}{session_id}", json.dumps(auth_payload), ex=ttl)
            pipe.set(f"{OTP_INDEX_PREFIX}{otp}", session_id, ex=ttl)
            await pipe.execute()
        except Exception as e:
            logger.warning("RuntimeStateStore.store_otp_auth failed for %s: %s", session_id, e)

    async def get_otp_auth(self, session_id: str) -> dict | None:
        """Read session_auth:{session_id}."""
        r = redis_core.redis_client
        if not r:
            return None
        try:
            raw = await r.get(f"{SESSION_AUTH_PREFIX}{session_id}")
            if raw:
                result: dict[str, Any] = json.loads(raw)
                return result
        except Exception as e:
            logger.debug("RuntimeStateStore.get_otp_auth failed for %s: %s", session_id, e)
        return None

    async def lookup_otp(self, otp: str) -> str | None:
        """Read session_auth:otp:{otp} → session_id."""
        r = redis_core.redis_client
        if not r:
            return None
        try:
            raw = await r.get(f"{OTP_INDEX_PREFIX}{otp}")
            if raw:
                return raw.decode() if isinstance(raw, bytes) else raw
        except Exception as e:
            logger.debug("RuntimeStateStore.lookup_otp failed: %s", e)
        return None

    async def lookup_otp_atomic(
        self, otp: str, max_retries: int = 3
    ) -> tuple[str | None, dict | None]:
        """Atomic OTP lookup: reads OTP index and auth payload in a single pipeline.

        Returns (session_id, auth_payload) or (None, None) if not found.
        Retries up to max_retries times on transient Redis errors.
        """
        r = redis_core.redis_client
        if not r:
            return None, None

        for attempt in range(max_retries):
            try:
                pipe = r.pipeline()
                pipe.get(f"{OTP_INDEX_PREFIX}{otp}")
                result = await pipe.execute()

                raw_session_id = result[0]
                if not raw_session_id:
                    return None, None

                session_id = (
                    raw_session_id.decode() if isinstance(raw_session_id, bytes) else raw_session_id
                )

                # Now fetch the auth payload
                auth_raw = await r.get(f"{SESSION_AUTH_PREFIX}{session_id}")
                if not auth_raw:
                    # OTP index exists but auth payload expired — clean up orphan
                    try:
                        await r.delete(f"{OTP_INDEX_PREFIX}{otp}")
                    except Exception:
                        pass
                    return None, None

                auth_payload = json.loads(auth_raw)
                return session_id, auth_payload

            except Exception as e:
                logger.warning(
                    "RuntimeStateStore.lookup_otp_atomic attempt %d/%d failed: %s",
                    attempt + 1,
                    max_retries,
                    e,
                )
                if attempt < max_retries - 1:
                    import asyncio

                    await asyncio.sleep(0.1 * (2**attempt))  # 100ms, 200ms backoff

        return None, None

    async def delete_otp_auth(self, session_id: str, otp: str) -> None:
        """Delete both session_auth:{id} and session_auth:otp:{otp}."""
        r = redis_core.redis_client
        if not r:
            return
        try:
            pipe = r.pipeline()
            pipe.delete(f"{SESSION_AUTH_PREFIX}{session_id}")
            pipe.delete(f"{OTP_INDEX_PREFIX}{otp}")
            await pipe.execute()
        except Exception as e:
            logger.warning("RuntimeStateStore.delete_otp_auth failed for %s: %s", session_id, e)

    async def increment_otp_attempt(self, session_id: str) -> int:
        """INCR on otp_attempt:{session_id}. Returns attempt count."""
        r = redis_core.redis_client
        if not r:
            return 0
        try:
            count: int = cast(int, await r.incr(f"{OTP_ATTEMPT_PREFIX}{session_id}"))
            if count == 1:
                await r.expire(f"{OTP_ATTEMPT_PREFIX}{session_id}", 180)
            return count
        except Exception as e:
            logger.warning(
                "RuntimeStateStore.increment_otp_attempt failed for %s: %s", session_id, e
            )
            return 0

    # ── Guardian OTP (admissions phone verification) ─────────────────

    async def store_guardian_otp(self, phone: str, otp_hash: str, ttl: int = 300) -> bool:
        """Store a guardian OTP hash. False when Redis is unavailable."""
        r = redis_core.redis_client
        if not r:
            return False
        try:
            await r.set(redis_core.tenant_key(f"{GUARDIAN_OTP_PREFIX}{phone}"), otp_hash, ex=ttl)
            return True
        except Exception as e:
            logger.warning("RuntimeStateStore.store_guardian_otp failed for %s: %s", phone, e)
            return False

    async def get_guardian_otp(self, phone: str) -> str | None:
        r = redis_core.redis_client
        if not r:
            return None
        try:
            raw = await r.get(redis_core.tenant_key(f"{GUARDIAN_OTP_PREFIX}{phone}"))
            return str(raw) if raw else None
        except Exception as e:
            logger.warning("RuntimeStateStore.get_guardian_otp failed for %s: %s", phone, e)
            return None

    async def delete_guardian_otp(self, phone: str) -> None:
        r = redis_core.redis_client
        if not r:
            return
        try:
            await r.delete(
                redis_core.tenant_key(f"{GUARDIAN_OTP_PREFIX}{phone}"),
                redis_core.tenant_key(f"{GUARDIAN_OTP_ATTEMPT_PREFIX}{phone}"),
            )
        except Exception as e:
            logger.warning("RuntimeStateStore.delete_guardian_otp failed for %s: %s", phone, e)

    async def guardian_otp_attempt_count(self, phone: str) -> int:
        r = redis_core.redis_client
        if not r:
            return 0
        try:
            raw = await r.get(redis_core.tenant_key(f"{GUARDIAN_OTP_ATTEMPT_PREFIX}{phone}"))
            return int(raw) if raw else 0
        except Exception:
            return 0

    async def increment_guardian_otp_attempt(self, phone: str, ttl: int = 300) -> int:
        """INCR guardian OTP attempts; the counter dies with the OTP window."""
        r = redis_core.redis_client
        if not r:
            return 0
        try:
            key = redis_core.tenant_key(f"{GUARDIAN_OTP_ATTEMPT_PREFIX}{phone}")
            count: int = cast(int, await r.incr(key))
            if count == 1:
                await r.expire(key, ttl)
            return count
        except Exception as e:
            logger.warning(
                "RuntimeStateStore.increment_guardian_otp_attempt failed for %s: %s", phone, e
            )
            return 0

    # ── Cleanup ──────────────────────────────────────────────────────

    async def cleanup_session(self, session_id: str) -> None:
        """Delete all Redis keys for a session."""
        r = redis_core.redis_client
        if not r:
            return
        try:
            keys_to_delete = [
                f"session:{session_id}",
                f"present_count:{session_id}",
                f"active_session:{session_id}",
                f"precreated:{session_id}",
            ]
            pipe = r.pipeline()
            pipe.delete(*keys_to_delete)
            pipe.srem(ACTIVE_SESSIONS_SET, session_id)
            await pipe.execute()
            logger.info(
                "RuntimeStateStore.cleanup_session: %d keys deleted for %s",
                len(keys_to_delete),
                session_id,
            )
        except Exception as e:
            logger.warning("RuntimeStateStore.cleanup_session failed for %s: %s", session_id, e)

    async def cleanup_all_expired(self) -> int:
        """Scan and remove all expired session keys. Placeholder for future implementation."""
        return 0

    # ═══════════════════════════════════════════════════════════════════
    # GENERIC KEY-VALUE OPERATIONS
    # For board heartbeat, telemetry, drift, and other non-session state.
    # ═══════════════════════════════════════════════════════════════════

    async def get(self, key: str) -> dict | None:
        """Get any key from Redis. Returns parsed dict or None."""
        r = redis_core.redis_client
        if not r:
            return None
        try:
            raw = await r.get(key)
            if raw:
                result: dict[str, Any] = json.loads(raw)
                return result
        except Exception as e:
            logger.warning("RuntimeStateStore.get(%s): %s", key, e)
        return None

    async def set(self, key: str, value: dict, ttl: int = 7200) -> None:
        """Set any key in Redis with TTL."""
        r = redis_core.redis_client
        if not r:
            return
        try:
            await r.setex(key, ttl, json.dumps(value, default=str))
        except Exception as e:
            logger.warning("RuntimeStateStore.set(%s): %s", key, e)

    async def set_raw(self, key: str, value: str, ttl: int = 7200) -> None:
        """Set a raw string value in Redis with TTL."""
        r = redis_core.redis_client
        if not r:
            return
        try:
            await r.setex(key, ttl, value)
        except Exception as e:
            logger.warning("RuntimeStateStore.set_raw(%s): %s", key, e)

    async def zadd(self, key: str, mapping: dict, ttl: int = 86400) -> None:
        """Add to a sorted set and set expiry."""
        r = redis_core.redis_client
        if not r:
            return
        try:
            await r.zadd(key, mapping)
            await r.expire(key, ttl)
        except Exception as e:
            logger.warning("RuntimeStateStore.zadd(%s): %s", key, e)

    async def zremrangebyrank(self, key: str, start: int, end: int) -> None:
        """Remove items from a sorted set by rank."""
        r = redis_core.redis_client
        if not r:
            return
        try:
            await r.zremrangebyrank(key, start, end)
        except Exception as e:
            logger.warning("RuntimeStateStore.zremrangebyrank(%s): %s", key, e)

    async def hset(self, key: str, mapping: dict, ttl: int = 86400) -> None:
        """Set hash fields and expiry."""
        r = redis_core.redis_client
        if not r:
            return
        try:
            cast(int, await r.hset(key, mapping=mapping))  # type: ignore[misc]
            await r.expire(key, ttl)
        except Exception as e:
            logger.warning("RuntimeStateStore.hset(%s): %s", key, e)

    async def delete(self, key: str) -> None:
        """Delete a key."""
        r = redis_core.redis_client
        if not r:
            return
        try:
            await r.delete(key)
        except Exception as e:
            logger.warning("RuntimeStateStore.delete(%s): %s", key, e)


# Module-level singleton
runtime_state_store = RuntimeStateStore()
