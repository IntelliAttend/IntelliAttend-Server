"""RFID credential registry — the physical half of the ID-card system.

One chip UID maps to at most one active person; one person holds at most one
active card. Every state transition is appended to ``rfid_card_events``.
Nothing is hard-deleted: retirement records keep the UID blacklist permanent.
"""

from __future__ import annotations
from app.core.tenancy.repository import guard_fetch_or_none, scope_select

import hashlib
import re
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import now
from app.models.id_card import IdCardDomain
from app.models.user import User
from app.models.rfid import (
    RfidAssignment,
    RfidCardEvent,
    RfidPhysicalCard,
    RfidUidBlacklist,
)
from app.modules.rfid.errors import (
    ActiveCardExistsError,
    AssignmentNotFoundError,
    BlacklistedUidError,
    CrossTenantError,
    InvalidStateError,
    InvalidUidError,
    LogicalCardMismatchError,
    PersonValidationError,
    UnknownUidError,
    UidConflictError,
)
from app.modules.rfid.schemas import ImportRequest, PhysicalCardCreate

# Allowed physical-card transitions. Terminal states have no outgoing edges.
_TRANSITIONS: dict[str, frozenset[str]] = {
    "IN_STOCK": frozenset({"ACTIVE", "RETIRED"}),
    "ACTIVE": frozenset({"SUSPENDED", "LOST", "DAMAGED", "RETURNED", "BLOCKED"}),
    "SUSPENDED": frozenset({"ACTIVE", "RETURNED", "BLOCKED", "LOST"}),
    "LOST": frozenset({"BLOCKED", "RETIRED"}),
    "DAMAGED": frozenset({"BLOCKED", "RETURNED", "RETIRED"}),
    "RETURNED": frozenset({"ACTIVE", "RETIRED", "DESTROYED"}),
    "BLOCKED": frozenset({"RETIRED", "DESTROYED"}),
    "RETIRED": frozenset(),
    "DESTROYED": frozenset(),
}

from app.modules.rfid.roles import SUPPORTED_ROLES as _ASSIGNABLE_ROLES

_UID_PATTERN = re.compile(r"^[0-9A-F]{4,32}$")


def normalize_uid(raw: str) -> str:
    """Normalise a reader string to upper-case hex, rejecting separators/noise."""
    cleaned = re.sub(r"[^0-9a-fA-F]", "", (raw or "").strip()).upper()
    if not _UID_PATTERN.fullmatch(cleaned):
        raise InvalidUidError()
    return cleaned


def uid_hash(uid: str) -> str:
    return hashlib.sha256(uid.encode("utf-8")).hexdigest()


class RfidRegistryService:
    """Inventory, assignment and lifecycle state machine."""

    # ------------------------------------------------------------ helpers
    @staticmethod
    async def _audit(
        session: AsyncSession,
        *,
        institution_id: str,
        action: str,
        actor: str | None,
        reason: str | None = None,
        physical: RfidPhysicalCard | None = None,
        assignment: RfidAssignment | None = None,
        before: str | None = None,
        after: str | None = None,
        detail: dict[str, Any] | None = None,
    ) -> RfidCardEvent:
        event = RfidCardEvent(
            institution_id=institution_id,
            physical_card_id=physical.id if physical else None,
            assignment_id=assignment.id if assignment else None,
            card_id=assignment.card_id if assignment else None,
            person_id=assignment.person_id if assignment else None,
            action=action,
            actor=actor,
            reason=reason,
            before_state=before,
            after_state=after,
            detail=detail,
        )
        session.add(event)
        return event

    @staticmethod
    async def _find_physical(
        session: AsyncSession, uid: str
    ) -> RfidPhysicalCard:
        """UIDs are globally unique by design — a chip cannot belong to two tenants."""
        card = (
            await session.execute(
                scope_select(
                    select(RfidPhysicalCard).where(RfidPhysicalCard.uid == uid),
                    RfidPhysicalCard,
                    allow_no_campus=True,  # uid globally unique; tenant derived from row
                )
            )
        ).scalar_one_or_none()
        if card is None:
            raise UnknownUidError()
        return card

    @staticmethod
    async def _is_blacklisted(
        session: AsyncSession, institution_id: str, uid: str
    ) -> bool:
        """Blacklist rows are tenant-owned: a foreign block must never deny us."""
        digest = uid_hash(uid)
        return (
            await session.execute(
                select(func.count())
                .select_from(RfidUidBlacklist)
                .where(
                    RfidUidBlacklist.institution_id == institution_id,
                    (RfidUidBlacklist.uid == uid) | (RfidUidBlacklist.uid_hash == digest),
                )
            )
        ).scalar() > 0

    @staticmethod
    async def _blacklist(
        session: AsyncSession,
        *,
        institution_id: str,
        uid: str,
        reason: str,
        actor: str | None,
    ) -> None:
        if await RfidRegistryService._is_blacklisted(session, institution_id, uid):
            return
        session.add(
            RfidUidBlacklist(
                institution_id=institution_id,
                uid=uid,
                uid_hash=uid_hash(uid),
                reason=reason[:100],
                created_by=actor,
            )
        )

    @staticmethod
    async def _active_assignment_for_person(
        session: AsyncSession, institution_id: str, person_id: str
    ) -> RfidAssignment | None:
        return (
            await session.execute(
                select(RfidAssignment).where(
                    RfidAssignment.institution_id == institution_id,
                    RfidAssignment.person_id == person_id,
                    RfidAssignment.state == "ACTIVE",
                )
            )
        ).scalar_one_or_none()

    @staticmethod
    async def _active_assignment_for_physical(
        session: AsyncSession, physical_card_id: int
    ) -> RfidAssignment | None:
        return (
            await session.execute(
                scope_select(
                    select(RfidAssignment).where(
                        RfidAssignment.physical_card_id == physical_card_id,
                        RfidAssignment.state == "ACTIVE",
                    ),
                    RfidAssignment,
                    allow_no_campus=True,  # reader-auth path; tenant from the physical card
                )
            )
        ).scalar_one_or_none()

    @staticmethod
    async def _active_assignment_for_card(
        session: AsyncSession, institution_id: str, card_id: int
    ) -> RfidAssignment | None:
        return (
            await session.execute(
                select(RfidAssignment).where(
                    RfidAssignment.institution_id == institution_id,
                    RfidAssignment.card_id == card_id,
                    RfidAssignment.state == "ACTIVE",
                )
            )
        ).scalar_one_or_none()

    # ---------------------------------------------------------- inventory
    @staticmethod
    async def register_card(
        session: AsyncSession, institution_id: str, payload: PhysicalCardCreate
    ) -> RfidPhysicalCard:
        uid = normalize_uid(payload.uid)
        exists = (
            await session.execute(
                select(func.count())
                .select_from(RfidPhysicalCard)
                .where(RfidPhysicalCard.uid == uid)
            )
        ).scalar()
        if exists:
            raise UidConflictError()
        card = RfidPhysicalCard(
            institution_id=institution_id,
            uid=uid,
            uid_hash=uid_hash(uid),
            technology=payload.technology,
            printed_serial=payload.printed_serial,
            batch=payload.batch,
            vendor=payload.vendor,
            acquired_at=payload.acquired_at,
            state="IN_STOCK",
        )
        session.add(card)
        await session.flush()
        await RfidRegistryService._audit(
            session,
            institution_id=institution_id,
            action="REGISTERED",
            actor=None,
            physical=card,
            after="IN_STOCK",
            detail={"uid": uid, "batch": payload.batch, "vendor": payload.vendor},
        )
        return card

    @staticmethod
    async def list_cards(
        session: AsyncSession, institution_id: str, *, state: str | None = None, limit: int = 100
    ) -> list[RfidPhysicalCard]:
        stmt = select(RfidPhysicalCard).where(RfidPhysicalCard.institution_id == institution_id)
        if state:
            stmt = stmt.where(RfidPhysicalCard.state == state)
        return list(
            (
                await session.execute(
                    stmt.order_by(RfidPhysicalCard.created_at.desc()).limit(min(limit, 500))
                )
            ).scalars().all()
        )

    @staticmethod
    async def import_cards(
        session: AsyncSession, institution_id: str, payload: ImportRequest
    ) -> dict[str, Any]:
        created: list[str] = []
        conflicts: list[str] = []
        invalid: list[str] = []
        for raw in dict.fromkeys(payload.uids):
            try:
                # Normalise here (not through Pydantic) so malformed strings land
                # in `invalid` instead of aborting the whole import.
                uid = normalize_uid(raw)
                card = await RfidRegistryService.register_card(
                    session,
                    institution_id,
                    PhysicalCardCreate(
                        uid=uid,
                        technology=payload.technology,
                        batch=payload.batch,
                        vendor=payload.vendor,
                    ),
                )
                created.append(card.uid)
            except UidConflictError:
                conflicts.append(raw)
            except InvalidUidError:
                invalid.append(raw)
        return {"created": created, "conflicts": conflicts, "invalid": invalid}

    # ---------------------------------------------------------- assignment
    @staticmethod
    async def assign(
        session: AsyncSession,
        institution_id: str,
        *,
        uid: str,
        person_id: str,
        person_role: str,
        actor: str | None = None,
        card_id: int | None = None,
    ) -> RfidAssignment:
        """Bind a physical card to a person. The tap-to-assign core operation."""
        if person_role not in _ASSIGNABLE_ROLES:
            raise PersonValidationError(
                "PERSON_ROLE_INVALID", f"Unsupported person role {person_role!r}"
            )
        user = (
            await session.execute(
                select(User).where(
                    User.id == person_id,
                    User.institution_id == institution_id,
                    User.is_active.is_(True),
                )
            )
        ).scalar_one_or_none()
        if user is None:
            raise PersonValidationError(
                "PERSON_NOT_FOUND", "Person is not an active user of this institution"
            )
        if str(user.role) != person_role:
            raise PersonValidationError(
                "PERSON_ROLE_MISMATCH", "Person role does not match the selected role"
            )

        normalized = normalize_uid(uid)
        physical = await RfidRegistryService._find_physical(session, normalized)
        if str(physical.institution_id) != str(institution_id):
            raise CrossTenantError()
        if await RfidRegistryService._is_blacklisted(session, institution_id, normalized):
            raise BlacklistedUidError()
        # Conflict first: an already-bound chip is the actionable error, even
        # though its state is also ACTIVE.
        if await RfidRegistryService._active_assignment_for_physical(session, physical.id):
            raise ActiveCardExistsError("This physical card")
        if physical.state not in {"IN_STOCK", "RETURNED"}:
            raise InvalidStateError(physical.state, "IN_STOCK or RETURNED")
        if await RfidRegistryService._active_assignment_for_person(
            session, institution_id, person_id
        ):
            raise ActiveCardExistsError("This person")

        logical: IdCardDomain | None = None
        if card_id is not None:
            logical = await guard_fetch_or_none(session.get(IdCardDomain, card_id))
            if logical is None or str(logical.institution_id) != str(institution_id):
                raise CrossTenantError()
            if logical.person_id != person_id:
                raise LogicalCardMismatchError()
            if logical.status not in {"ISSUED", "ACTIVE"}:
                raise InvalidStateError(logical.status, "ISSUED or ACTIVE")
            if await RfidRegistryService._active_assignment_for_card(
                session, institution_id, logical.id
            ):
                raise ActiveCardExistsError("This logical card")

        before = physical.state
        assignment = RfidAssignment(
            institution_id=institution_id,
            physical_card_id=physical.id,
            card_id=card_id,
            person_id=person_id,
            person_role=person_role,
            state="ACTIVE",
            assigned_at=now(),
            assigned_by=actor,
        )
        session.add(assignment)
        physical.state = "ACTIVE"
        if logical is not None:
            from app.modules.id_cards.engine import IdentityCardEngine

            await IdentityCardEngine.activate(session, logical)
        await session.flush()
        await RfidRegistryService._audit(
            session,
            institution_id=institution_id,
            action="ASSIGNED",
            actor=actor,
            physical=physical,
            assignment=assignment,
            before=before,
            after="ACTIVE",
        )
        return assignment

    @staticmethod
    async def list_assignments(
        session: AsyncSession, institution_id: str, *, person_id: str | None = None
    ) -> list[RfidAssignment]:
        stmt = select(RfidAssignment).where(RfidAssignment.institution_id == institution_id)
        if person_id:
            stmt = stmt.where(RfidAssignment.person_id == person_id)
        return list(
            (
                await session.execute(stmt.order_by(RfidAssignment.assigned_at.desc()))
            ).scalars().all()
        )

    # ------------------------------------------------------- lifecycle ops
    @staticmethod
    async def set_state(
        session: AsyncSession,
        institution_id: str,
        *,
        uid: str,
        target: str,
        reason: str,
        actor: str | None = None,
        blacklist: bool = False,
    ) -> RfidPhysicalCard:
        """Move a physical card through its lifecycle, releasing any binding."""
        normalized = normalize_uid(uid)
        physical = await RfidRegistryService._find_physical(session, normalized)
        if str(physical.institution_id) != str(institution_id):
            raise CrossTenantError()
        before = physical.state
        if target not in _TRANSITIONS.get(before, frozenset()):
            raise InvalidStateError(before, " or ".join(sorted(_TRANSITIONS.get(before, ()))) or "terminal")

        assignment = await RfidRegistryService._active_assignment_for_physical(session, physical.id)
        if assignment is not None:
            assignment.state = "RELEASED"
            assignment.released_at = now()
            assignment.release_reason = reason[:100]
            await RfidRegistryService._audit(
                session,
                institution_id=institution_id,
                action="RELEASED",
                actor=actor,
                physical=physical,
                assignment=assignment,
                before="ACTIVE",
                after="RELEASED",
                reason=reason,
            )

        physical.state = target
        if target in {"RETIRED", "DESTROYED"}:
            physical.retired_at = now()
            physical.deleted_at = now()
        if blacklist or target in {"LOST", "BLOCKED"}:
            await RfidRegistryService._blacklist(
                session, institution_id=institution_id, uid=normalized, reason=reason, actor=actor
            )
        await session.flush()
        await RfidRegistryService._audit(
            session,
            institution_id=institution_id,
            action=target,
            actor=actor,
            physical=physical,
            assignment=assignment,
            before=before,
            after=target,
            reason=reason,
        )
        return physical

    @staticmethod
    async def block_for_logical_card(
        session: AsyncSession,
        institution_id: str,
        card_id: int,
        *,
        reason: str,
        actor: str | None = None,
    ) -> None:
        """Disable every live credential bound to a lost/revoked logical card.

        Transaction-safe: the caller owns the commit. Terminal BLACKLISTED and
        RETIRED credentials are never downgraded or reassigned.
        """
        assignments = (
            await session.execute(
                select(RfidAssignment).where(
                    RfidAssignment.institution_id == institution_id,
                    RfidAssignment.card_id == card_id,
                    RfidAssignment.state == "ACTIVE",
                )
            )
        ).scalars().all()
        for assignment in assignments:
            physical = await guard_fetch_or_none(session.get(RfidPhysicalCard, assignment.physical_card_id))
            if physical is None or str(physical.institution_id) != str(institution_id):
                continue
            if physical.state in {"RETIRED", "DESTROYED"}:
                continue
            if await RfidRegistryService._is_blacklisted(
                session, institution_id, physical.uid
            ):
                continue
            if physical.state == "BLOCKED":
                continue
            await RfidRegistryService.set_state(
                session,
                institution_id,
                uid=physical.uid,
                target="BLOCKED",
                reason=reason,
                actor=actor,
                blacklist=True,
            )

    @staticmethod
    async def release(
        session: AsyncSession,
        institution_id: str,
        *,
        assignment_id: int,
        reason: str,
        actor: str | None = None,
        target_state: str = "RETURNED",
    ) -> RfidAssignment:
        assignment = await guard_fetch_or_none(session.get(RfidAssignment, assignment_id))
        if assignment is None or str(assignment.institution_id) != str(institution_id):
            raise AssignmentNotFoundError()
        if assignment.state != "ACTIVE":
            raise InvalidStateError(assignment.state, "ACTIVE")
        physical = await guard_fetch_or_none(session.get(RfidPhysicalCard, assignment.physical_card_id))
        if physical is None:
            raise UnknownUidError()
        if str(physical.institution_id) != str(institution_id):
            raise CrossTenantError()
        if target_state not in _TRANSITIONS.get(physical.state, frozenset()):
            raise InvalidStateError(physical.state, target_state)

        before = physical.state
        assignment.state = "RELEASED"
        assignment.released_at = now()
        assignment.release_reason = reason[:100]
        physical.state = target_state
        if target_state in {"RETIRED", "DESTROYED"}:
            physical.retired_at = now()
            physical.deleted_at = now()
        await session.flush()
        await RfidRegistryService._audit(
            session,
            institution_id=institution_id,
            action="RELEASED",
            actor=actor,
            physical=physical,
            assignment=assignment,
            before=before,
            after=target_state,
            reason=reason,
        )
        return assignment

    # -------------------------------------------------------------- lookup
    @staticmethod
    async def lookup(
        session: AsyncSession, institution_id: str, uid: str
    ) -> dict[str, Any]:
        """Resolve a UID for readers. Denials carry a stable reason code."""
        normalized = normalize_uid(uid)
        physical = (
            await session.execute(
                scope_select(
                    select(RfidPhysicalCard).where(RfidPhysicalCard.uid == normalized),
                    RfidPhysicalCard,
                    allow_no_campus=True,  # uid globally unique; tenant derived from row
                )
            )
        ).scalar_one_or_none()
        if physical is None:
            return {"active": False, "reason": "UNKNOWN_UID"}
        if str(physical.institution_id) != str(institution_id):
            return {"active": False, "reason": "CROSS_TENANT"}
        if await RfidRegistryService._is_blacklisted(session, institution_id, normalized):
            return {"active": False, "reason": "BLACKLISTED"}
        if physical.state != "ACTIVE":
            return {"active": False, "reason": physical.state}
        assignment = await RfidRegistryService._active_assignment_for_physical(session, physical.id)
        if assignment is None:
            return {"active": False, "reason": "UNASSIGNED"}
        return {
            "active": True,
            "reason": "ACTIVE",
            "person_id": assignment.person_id,
            "person_role": assignment.person_role,
            "card_id": assignment.card_id,
            "assignment_id": assignment.id,
            "physical_card_id": physical.id,
            "uid": physical.uid,
        }

    @staticmethod
    async def lookup_any(session: AsyncSession, uid: str) -> dict[str, Any]:
        """Resolve a UID without a tenant context (device-initiated flows only).

        Used by existing SmartBoard / bus tap paths that authenticate the device
        rather than a user. Returns the owning tenant in the result so callers
        can apply their own tenant checks before marking attendance.
        """
        normalized = normalize_uid(uid)
        physical = (
            await session.execute(
                scope_select(
                    select(RfidPhysicalCard).where(RfidPhysicalCard.uid == normalized),
                    RfidPhysicalCard,
                    allow_no_campus=True,  # uid globally unique; tenant derived from row
                )
            )
        ).scalar_one_or_none()
        if physical is None:
            return {"active": False, "reason": "UNKNOWN_UID"}
        tenant = str(physical.institution_id)
        result = await RfidRegistryService.lookup(session, tenant, normalized)
        result["institution_id"] = tenant
        return result

    @staticmethod
    async def events(
        session: AsyncSession, institution_id: str, *, limit: int = 100
    ) -> list[RfidCardEvent]:
        stmt = (
            select(RfidCardEvent)
            .where(RfidCardEvent.institution_id == institution_id)
            .order_by(RfidCardEvent.created_at.desc(), RfidCardEvent.id.desc())
            .limit(min(limit, 500))
        )
        return list((await session.execute(stmt)).scalars().all())
