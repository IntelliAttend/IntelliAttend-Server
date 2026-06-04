"""
Idempotency Key service — RFC-style "Idempotency-Key" support for the
attendance verify endpoint.

CONTRACT
  The student app's PendingScansService generates a unique key per scan
  (`scan_<microseconds>_<rand>`). It sends the same key on every retry of
  that scan. The server commits to:

    1. The first request to arrive with a given key is processed normally.
    2. Subsequent requests with the same key receive the **exact same
       response** the first request produced — same status code, same body.
    3. While the first request is still being processed, concurrent
       arrivals receive HTTP 409 with `RETRY_LATER` so the client backs off
       (which the Hive queue already does on transient errors).
    4. If the original worker crashes mid-processing, the IN_PROGRESS
       sentinel expires in 30s and the next retry can proceed.

WHY TWO TTLS
  IN_PROGRESS (30s) — bounds blast radius of a crashed worker.
  Cached result (4h) — covers a student whose phone died and came back
  hours later; their Hive queue still drains to the same answer.

RACE CONDITIONS HANDLED
  Race A — two retries arrive simultaneously, server hasn't seen either:
    Atomic SETNX guarantees exactly one acquires the slot. The other
    sees IN_PROGRESS and gets 409, which the Hive queue treats as a
    transient error (markFailed + retry after backoff).

  Race B — retry arrives while original is still in-flight on another worker:
    Same as Race A — second arrival sees IN_PROGRESS, returns 409 quickly
    without blocking on the first worker's completion.

  Race C — worker crashes after SETNX but before store_result:
    The 30s IN_PROGRESS TTL auto-expires, freeing the slot. The next
    retry from the Hive queue acquires fresh and processes normally.
"""
import json
import logging
from typing import Any

from app.core import redis as redis_core

logger = logging.getLogger(__name__)


class IdempotencyService:
    SENTINEL = "__IN_PROGRESS__"
    INPROGRESS_TTL_SECONDS = 30
    RESULT_TTL_SECONDS = 4 * 60 * 60  # 4 hours

    @staticmethod
    def _key(idem: str) -> str:
        return f"idem:attendance:{idem}"

    @staticmethod
    async def acquire_or_get_cached(
        idempotency_key: str,
    ) -> tuple[bool, dict | None, bool]:
        """
        Atomic check-and-set on the idempotency slot.

        Returns a 3-tuple:
            (acquired, cached_response, is_in_progress)

            - (True,  None,   False) → first arrival; caller must process and
                                       call `store_result()` when done.
            - (False, dict,   False) → cached response exists; return as-is.
            - (False, None,   True)  → another worker is processing; caller
                                       should raise 409 RETRY_LATER.
        """
        if redis_core.redis_client is None:
            # Redis is the *only* shock-absorber for idempotency. Without it
            # we cannot guarantee exactly-once. Fail open (allow processing)
            # but log loudly so on-call SREs notice the gap.
            logger.error(
                "🚨 Idempotency check skipped — Redis unavailable. "
                "Concurrent retries may double-process key=%s",
                idempotency_key,
            )
            return True, None, False

        key = IdempotencyService._key(idempotency_key)

        # Phase 1: try to acquire the slot atomically (NX = only if not exists).
        acquired = await redis_core.redis_client.set(
            key,
            IdempotencyService.SENTINEL,
            ex=IdempotencyService.INPROGRESS_TTL_SECONDS,
            nx=True,
        )
        if acquired:
            return True, None, False

        # Phase 2: someone else got here first. Read what's stored.
        existing = await redis_core.redis_client.get(key)
        if existing == IdempotencyService.SENTINEL:
            # Another worker is actively processing — tell caller to 409.
            return False, None, True
        if existing is None:
            # The slot expired between our SETNX failure and this GET
            # (Race C recovery path). Recurse once — the retry almost
            # certainly acquires on the second SETNX.
            return await IdempotencyService.acquire_or_get_cached(idempotency_key)
        try:
            return False, json.loads(existing), False
        except json.JSONDecodeError:
            logger.error(
                "Corrupt idempotency cache for key=%s (val=%r); deleting and retrying",
                idempotency_key,
                existing,
            )
            await redis_core.redis_client.delete(key)
            return await IdempotencyService.acquire_or_get_cached(idempotency_key)

    @staticmethod
    async def store_result(idempotency_key: str, response: dict[str, Any]) -> None:
        """Cache the final response so future retries return it byte-identically.

        Call on **both** success AND deterministic 4xx rejections (HMAC mismatch,
        token expired, trust rejected). Do NOT call for 5xx — those should remain
        retryable. Use `release_on_failure` for server errors instead.
        """
        if redis_core.redis_client is None:
            return
        try:
            payload = json.dumps(response, default=str)
        except (TypeError, ValueError) as e:
            logger.error("Could not JSON-encode idempotency result for key=%s: %s", idempotency_key, e)
            return
        await redis_core.redis_client.set(
            IdempotencyService._key(idempotency_key),
            payload,
            ex=IdempotencyService.RESULT_TTL_SECONDS,
        )

    @staticmethod
    async def release_on_failure(idempotency_key: str) -> None:
        """Free the slot so the client can retry.

        Use for 5xx responses and uncaught exceptions — anything where the
        caller's intent to retry on the next drain cycle is valid. This
        deletes the IN_PROGRESS sentinel before its 30s TTL would naturally
        expire, allowing the Hive queue to retry immediately on reconnect.
        """
        if redis_core.redis_client is None:
            return
        await redis_core.redis_client.delete(IdempotencyService._key(idempotency_key))
