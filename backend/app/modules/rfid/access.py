"""Adaptive access resolver — one decision engine for every zone type.

Readers, zones and policies are data, so a college can enable attendance,
transport, library, a specific lab or a gate without a code change. The core
returns ALLOW/DENY + a stable reason and writes the generic tap ledger.
"""

from __future__ import annotations
from app.core.tenancy.repository import guard_fetch_or_none, scope_select

import hashlib
import secrets
from datetime import datetime

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import now
from app.models.id_card import IdCardDomain
from app.models.rfid import (
    RfidAccessPolicy,
    RfidCardEvent,
    RfidReader,
    RfidTapEvent,
    RfidZone,
)
from app.modules.idcard_institution.settings import zone_enabled
from app.modules.rfid.roles import unsupported_roles
from app.modules.rfid.errors import (
    CrossTenantError,
    InvalidStateError,
    ReaderAuthError,
    ZoneDisabledError,
)
from app.modules.rfid.registry import RfidRegistryService, normalize_uid
from app.modules.rfid.schemas import PolicyCreate, ReaderCreate, ZoneCreate


class RfidAccessResolver:
    """Zone/policy CRUD and the generic tap decision pipeline."""

    # --------------------------------------------------------------- zones
    @staticmethod
    async def create_zone(
        session: AsyncSession, institution_id: str, payload: ZoneCreate
    ) -> RfidZone:
        zone = RfidZone(
            institution_id=institution_id,
            code=payload.code,
            name=payload.name,
            zone_type=payload.zone_type.strip().upper(),
            location=payload.location,
            enabled=payload.enabled,
        )
        session.add(zone)
        await session.flush()
        return zone

    @staticmethod
    async def list_zones(
        session: AsyncSession, institution_id: str
    ) -> list[RfidZone]:
        stmt = (
            select(RfidZone)
            .where(RfidZone.institution_id == institution_id)
            .order_by(RfidZone.code)
        )
        return list((await session.execute(stmt)).scalars().all())

    # ------------------------------------------------------------- readers
    @staticmethod
    async def create_reader(
        session: AsyncSession, institution_id: str, payload: ReaderCreate
    ) -> RfidReader:
        if payload.zone_id is not None:
            zone = await guard_fetch_or_none(session.get(RfidZone, payload.zone_id))
            if zone is None or str(zone.institution_id) != str(institution_id):
                raise CrossTenantError()
        reader = RfidReader(
            institution_id=institution_id,
            device_uid=payload.device_uid,
            pairing_secret_hash=hashlib.sha256(payload.pairing_secret.encode("utf-8")).hexdigest(),
            label=payload.label,
            zone_id=payload.zone_id,
            status="ACTIVE",
        )
        session.add(reader)
        await session.flush()
        return reader

    @staticmethod
    async def list_readers(
        session: AsyncSession, institution_id: str
    ) -> list[RfidReader]:
        stmt = (
            select(RfidReader)
            .where(RfidReader.institution_id == institution_id)
            .order_by(RfidReader.device_uid)
        )
        return list((await session.execute(stmt)).scalars().all())

    @staticmethod
    async def set_reader_status(
        session: AsyncSession, institution_id: str, reader_id: int, status: str,
        *, actor: str | None = None,
    ) -> RfidReader:
        reader = await guard_fetch_or_none(session.get(RfidReader, reader_id))
        if reader is None or str(reader.institution_id) != str(institution_id):
            raise CrossTenantError()
        if status not in {"ACTIVE", "DISABLED"}:
            raise InvalidStateError(status, "ACTIVE or DISABLED")
        if reader.status == status:
            return reader
        before = reader.status
        reader.status = status
        session.add(
            RfidCardEvent(
                institution_id=institution_id,
                action="READER_ENABLED" if status == "ACTIVE" else "READER_DISABLED",
                actor=actor,
                before_state=before,
                after_state=status,
                detail={"reader_id": reader.id, "zone_id": reader.zone_id, "device_uid": reader.device_uid},
            )
        )
        await session.flush()
        return reader

    @staticmethod
    async def rotate_reader_secret(
        session: AsyncSession,
        institution_id: str,
        reader_id: int,
        *,
        actor: str | None = None,
    ) -> str:
        """Issue a new one-time pairing secret for an existing reader.

        The plaintext is returned to the caller exactly once; only its hash is
        persisted. The previous secret stops working immediately.
        """
        reader = await guard_fetch_or_none(session.get(RfidReader, reader_id))
        if reader is None or str(reader.institution_id) != str(institution_id):
            raise CrossTenantError()
        secret = secrets.token_urlsafe(32)
        reader.pairing_secret_hash = hashlib.sha256(secret.encode("utf-8")).hexdigest()
        session.add(
            RfidCardEvent(
                institution_id=institution_id,
                action="READER_SECRET_ROTATED",
                actor=actor,
                before_state=reader.status,
                after_state=reader.status,
                detail={"reader_id": reader.id, "device_uid": reader.device_uid},
            )
        )
        await session.flush()
        return secret

    # ------------------------------------------------------------- policies
    @staticmethod
    async def create_policy(
        session: AsyncSession, institution_id: str, payload: PolicyCreate
    ) -> RfidAccessPolicy:
        zone = await guard_fetch_or_none(session.get(RfidZone, payload.zone_id))
        if zone is None or str(zone.institution_id) != str(institution_id):
            raise CrossTenantError()
        invalid = unsupported_roles(payload.allowed_roles)
        if invalid:
            raise InvalidStateError(", ".join(sorted(invalid)), "supported RFID roles")
        # allowed_from > allowed_until is a valid overnight window (22:00-06:00).
        previous = (
            await session.execute(
                select(func.max(RfidAccessPolicy.version)).where(
                    RfidAccessPolicy.zone_id == payload.zone_id
                )
            )
        ).scalar()
        policy = RfidAccessPolicy(
            institution_id=institution_id,
            zone_id=payload.zone_id,
            version=int(previous or 0) + 1,
            allowed_roles=payload.allowed_roles,
            allowed_person_ids=payload.allowed_person_ids,
            days_of_week=payload.days_of_week,
            allowed_from=payload.allowed_from,
            allowed_until=payload.allowed_until,
            require_active_card=payload.require_active_card,
            priority=payload.priority,
            enabled=payload.enabled,
            effective_from=payload.effective_from,
            effective_until=payload.effective_until,
        )
        session.add(policy)
        await session.flush()
        return policy

    @staticmethod
    async def list_policies(
        session: AsyncSession, institution_id: str, zone_id: int | None = None
    ) -> list[RfidAccessPolicy]:
        stmt = select(RfidAccessPolicy).where(RfidAccessPolicy.institution_id == institution_id)
        if zone_id is not None:
            stmt = stmt.where(RfidAccessPolicy.zone_id == zone_id)
        return list(
            (
                await session.execute(
                    stmt.order_by(RfidAccessPolicy.zone_id, RfidAccessPolicy.version.desc())
                )
            ).scalars().all()
        )

    @staticmethod
    async def set_zone_enabled(
        session: AsyncSession,
        institution_id: str,
        zone_id: int,
        *,
        enabled: bool,
        actor: str | None = None,
        reason: str = "",
    ) -> RfidZone:
        """Institution control of one zone only — other zones are unaffected."""
        zone = await guard_fetch_or_none(session.get(RfidZone, zone_id))
        if zone is None or str(zone.institution_id) != str(institution_id):
            raise CrossTenantError()
        before = zone.enabled
        zone.enabled = enabled
        session.add(
            RfidCardEvent(
                institution_id=institution_id,
                action="ZONE_ENABLED" if enabled else "ZONE_DISABLED",
                actor=actor,
                before_state="ENABLED" if before else "DISABLED",
                after_state="ENABLED" if enabled else "DISABLED",
                reason=reason[:100] if reason else None,
                detail={"zone_id": zone.id, "code": zone.code, "zone_type": zone.zone_type},
            )
        )
        await session.flush()
        return zone

    @staticmethod
    async def update_policy(
        session: AsyncSession, institution_id: str, policy_id: int, payload: Any, *, actor: str | None = None
    ) -> RfidAccessPolicy:
        """Create a new immutable policy version and deactivate the old one."""
        previous = await guard_fetch_or_none(session.get(RfidAccessPolicy, policy_id))
        if previous is None or str(previous.institution_id) != str(institution_id):
            raise CrossTenantError()
        replacement = await RfidAccessResolver.create_policy(session, institution_id, payload)
        previous.enabled = False
        session.add(
            RfidCardEvent(
                institution_id=institution_id,
                action="POLICY_VERSION_CREATED",
                actor=actor,
                before_state=str(previous.version),
                after_state=str(replacement.version),
                detail={"zone_id": replacement.zone_id},
            )
        )
        await session.flush()
        return replacement

    @staticmethod
    async def disable_policy(
        session: AsyncSession, institution_id: str, policy_id: int, *, actor: str | None = None
    ) -> RfidAccessPolicy:
        policy = await guard_fetch_or_none(session.get(RfidAccessPolicy, policy_id))
        if policy is None or str(policy.institution_id) != str(institution_id):
            raise CrossTenantError()
        policy.enabled = False
        session.add(
            RfidCardEvent(
                institution_id=institution_id,
                action="POLICY_DISABLED",
                actor=actor,
                after_state="DISABLED",
                detail={"zone_id": policy.zone_id, "version": policy.version},
            )
        )
        await session.flush()
        return policy

    # -------------------------------------------------------------- resolve
    @staticmethod
    def _policy_allows(policy: RfidAccessPolicy, identity: dict[str, Any], at: datetime) -> tuple[bool, str]:
        # None means "not restricted"; an explicit empty list denies everyone.
        if policy.allowed_roles is not None and identity.get("person_role") not in policy.allowed_roles:
            return False, "ROLE_NOT_ALLOWED"
        if policy.allowed_person_ids is not None and identity.get("person_id") not in policy.allowed_person_ids:
            return False, "PERSON_NOT_ALLOWED"
        if policy.days_of_week and at.weekday() not in policy.days_of_week:
            return False, "OUTSIDE_TIME_WINDOW"
        clock = at.strftime("%H:%M")
        if policy.allowed_from and policy.allowed_until:
            if policy.allowed_from <= policy.allowed_until:
                inside = policy.allowed_from <= clock <= policy.allowed_until
            else:
                # Overnight window: 22:00-06:00 covers >=22:00 or <=06:00.
                inside = clock >= policy.allowed_from or clock <= policy.allowed_until
            if not inside:
                return False, "OUTSIDE_TIME_WINDOW"
        elif policy.allowed_from and clock < policy.allowed_from:
            return False, "OUTSIDE_TIME_WINDOW"
        elif policy.allowed_until and clock > policy.allowed_until:
            return False, "OUTSIDE_TIME_WINDOW"
        return True, "ACTIVE"

    @staticmethod
    async def _card_problem(
        session: AsyncSession,
        institution_id: str,
        identity: dict[str, Any],
        *,
        require_active_card: bool,
    ) -> str | None:
        """Verify the physical credential's linked logical card before ALLOW."""
        card_id = identity.get("card_id")
        if card_id is None:
            return "NO_LOGICAL_CARD" if require_active_card else None
        card = await guard_fetch_or_none(session.get(IdCardDomain, card_id))
        if card is None or str(card.institution_id) != str(institution_id):
            return "CARD_TENANT_MISMATCH"
        if card.person_id != identity.get("person_id"):
            return "CARD_PERSON_MISMATCH"
        if card.status not in {"ISSUED", "ACTIVE"}:
            return "CARD_NOT_ACTIVE"
        if require_active_card and card.status != "ACTIVE":
            return "CARD_NOT_ACTIVE"
        return None

    @staticmethod
    async def resolve(
        session: AsyncSession,
        institution_id: str,
        *,
        reader_device_uid: str,
        uid: str,
        context: dict[str, Any] | None = None,
        dedupe_key: str | None = None,
        occurred_at: datetime | None = None,
        at: datetime | None = None,
        source: str = "DEVICE",
    ) -> dict[str, Any]:
        """Resolve one tap. All outcomes (including denials) are logged."""
        evaluated_at = at or now()
        normalized = normalize_uid(uid)

        reader = (
            await session.execute(
                scope_select(
                    select(RfidReader).where(RfidReader.device_uid == reader_device_uid),
                    RfidReader,
                    allow_no_campus=True,  # device-auth: tenant derived from the row
                )
            )
        ).scalar_one_or_none()
        if reader is None or str(reader.institution_id) != str(institution_id):
            raise ReaderAuthError()
        if reader.status != "ACTIVE":
            raise ReaderAuthError("READER_DISABLED", "Reader is disabled")
        zone = await guard_fetch_or_none(session.get(RfidZone, reader.zone_id)) if reader.zone_id else None
        if zone is None or str(zone.institution_id) != str(institution_id):
            raise ZoneDisabledError()
        if not zone.enabled or not await zone_enabled(
            session, institution_id, zone.code, zone.zone_type
        ):
            raise ZoneDisabledError()

        if dedupe_key:
            replayed = (
                await session.execute(
                    select(RfidTapEvent).where(
                        RfidTapEvent.institution_id == institution_id,
                        RfidTapEvent.dedupe_key == dedupe_key,
                    )
                )
            ).scalar_one_or_none()
            if replayed is not None:
                return {
                    "decision": replayed.decision,
                    "reason": replayed.reason,
                    "person_id": replayed.person_id,
                    "card_id": replayed.card_id,
                    "zone_id": replayed.zone_id,
                    "zone_type": zone.zone_type,
                    "reader_id": reader.id,
                    "context": replayed.context,
                    "evaluated_at": replayed.received_at,
                    "source": replayed.source,
                }

        policy_stmt = (
            select(RfidAccessPolicy)
            .where(
                RfidAccessPolicy.institution_id == institution_id,
                RfidAccessPolicy.zone_id == zone.id,
                RfidAccessPolicy.enabled.is_(True),
            )
            .order_by(RfidAccessPolicy.priority.desc(), RfidAccessPolicy.version.desc())
        )
        policies = list((await session.execute(policy_stmt)).scalars().all())
        effective = next(
            (
                p
                for p in policies
                if (p.effective_from is None or p.effective_from <= evaluated_at)
                and (p.effective_until is None or p.effective_until >= evaluated_at)
            ),
            None,
        )

        identity = await RfidRegistryService.lookup(session, institution_id, normalized)
        card_reason: str | None = None
        if effective is not None and identity.get("active"):
            card_reason = await RfidAccessResolver._card_problem(
                session, institution_id, identity,
                require_active_card=bool(effective.require_active_card),
            )
        if effective is None:
            decision, reason = "DENY", "POLICY_NOT_FOUND"
        elif not identity.get("active"):
            decision, reason = "DENY", str(identity.get("reason", "UNKNOWN"))
        elif card_reason:
            decision, reason = "DENY", card_reason
        else:
            allowed, reason = RfidAccessResolver._policy_allows(effective, identity, evaluated_at)
            decision = "ALLOW" if allowed else "DENY"

        event = RfidTapEvent(
            institution_id=institution_id,
            reader_id=reader.id,
            zone_id=zone.id,
            uid=normalized,
            uid_hash=hashlib.sha256(normalized.encode("utf-8")).hexdigest(),
            person_id=identity.get("person_id"),
            card_id=identity.get("card_id"),
            decision=decision,
            reason=reason,
            context=context,
            source=source,
            dedupe_key=dedupe_key,
            occurred_at=occurred_at,
            received_at=evaluated_at,
        )
        session.add(event)
        await session.flush()
        return {
            "decision": decision,
            "reason": reason,
            "person_id": identity.get("person_id"),
            "card_id": identity.get("card_id"),
            "zone_id": zone.id,
            "zone_type": zone.zone_type,
            "reader_id": reader.id,
            "context": context,
            "evaluated_at": evaluated_at,
            "source": source,
        }

    @staticmethod
    async def simulate(
        session: AsyncSession,
        institution_id: str,
        *,
        zone_id: int,
        uid: str,
        reader_id: int | None = None,
        context: dict[str, Any] | None = None,
        dedupe_key: str | None = None,
        occurred_at: datetime | None = None,
        at: datetime | None = None,
    ) -> dict[str, Any]:
        """Admin simulation: same resolver, no device secret, tagged as SIMULATED."""
        from app.modules.rfid.errors import ReaderZoneMismatchError, SimulationReaderError

        simulated_context = dict(context or {})
        simulated_context["simulated"] = True
        normalized = normalize_uid(uid)
        evaluated_at = at or now()

        if reader_id is not None:
            reader = await guard_fetch_or_none(session.get(RfidReader, reader_id))
            if reader is None or str(reader.institution_id) != str(institution_id):
                raise CrossTenantError()
            if reader.zone_id != zone_id:
                raise ReaderZoneMismatchError()
            if reader.status != "ACTIVE":
                # Disabled reader: emit a real logged denial, not an exception.
                session.add(
                    RfidTapEvent(
                        institution_id=institution_id,
                        reader_id=reader.id,
                        zone_id=zone_id,
                        uid=normalized,
                        uid_hash=hashlib.sha256(normalized.encode("utf-8")).hexdigest(),
                        person_id=None,
                        card_id=None,
                        decision="DENY",
                        reason="READER_DISABLED",
                        context=simulated_context,
                        source="SIMULATED",
                        dedupe_key=dedupe_key,
                        occurred_at=occurred_at,
                        received_at=evaluated_at,
                    )
                )
                await session.flush()
                zone = await guard_fetch_or_none(session.get(RfidZone, zone_id))
                return {
                    "decision": "DENY",
                    "reason": "READER_DISABLED",
                    "person_id": None,
                    "card_id": None,
                    "zone_id": zone_id,
                    "zone_type": zone.zone_type if zone is not None else None,
                    "reader_id": reader.id,
                    "reader_label": reader.label,
                    "reader_device_uid": reader.device_uid,
                    "context": simulated_context,
                    "evaluated_at": evaluated_at,
                    "source": "SIMULATED",
                }
        else:
            reader = (
                await session.execute(
                    select(RfidReader).where(
                        RfidReader.institution_id == institution_id,
                        RfidReader.zone_id == zone_id,
                        RfidReader.status == "ACTIVE",
                    ).order_by(RfidReader.device_uid)
                )
            ).scalars().first()
            if reader is None:
                raise SimulationReaderError()

        decision = await RfidAccessResolver.resolve(
            session,
            institution_id,
            reader_device_uid=reader.device_uid,
            uid=uid,
            context=simulated_context,
            dedupe_key=dedupe_key,
            occurred_at=occurred_at,
            at=at,
            source="SIMULATED",
        )
        decision["reader_label"] = reader.label
        decision["reader_device_uid"] = reader.device_uid
        return decision

    @staticmethod
    async def tap_events(
        session: AsyncSession, institution_id: str, *, limit: int = 100
    ) -> list[RfidTapEvent]:
        stmt = (
            select(RfidTapEvent)
            .where(RfidTapEvent.institution_id == institution_id)
            .order_by(RfidTapEvent.received_at.desc(), RfidTapEvent.id.desc())
            .limit(min(limit, 500))
        )
        return list((await session.execute(stmt)).scalars().all())
