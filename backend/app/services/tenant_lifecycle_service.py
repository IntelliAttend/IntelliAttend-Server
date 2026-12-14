"""TenantLifecycleService — the tenant lifecycle, applied.

This is where the machine in `app/core/tenant_lifecycle.py` meets the
database. Three responsibilities, in this order:

1. **Move a tenant between states, and only legally.** Every move goes
   through `transition()`. There is no other way to change a tenant's
   status, and no move happens that the machine has not declared.

2. **Refuse to go live until the tenant is ready.** `activate` is gated on
   the readiness gate. A tenant with no timetable cannot reach `active`,
   so no school ever signs in to a half-built product.

3. **Make the exit a process, not a column flip.** Offboarding has steps:
   export the data, observe the retention promise, close any open support
   session, then archive. Each step is recorded, and the archive is refused
   until the earlier ones are done.

Every mutation writes a `PlatformAuditEvent`. The tenant's history is
therefore reconstructable years later: who moved it, when, why, and from
which state.

Two rules the code holds to:

- **Nothing is destroyed here.** `complete_exit` archives a tenant and
  leaves its data in place. Purging is a separate, explicit operation with
  its own guards, because deleting a school's data is the one thing in
  this system that cannot be undone.
- **The platform operator is not the tenant.** These functions run without
  a TenantContext, because they are about tenants rather than inside one.
  Every query names its `institution_id` explicitly.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.tenant_lifecycle import (
    ARCHETYPES,
    LIFECYCLE_STATES,
    LIVE_STATE,
    ONBOARDING_STEPS,
    TRANSITIONS,
    IllegalTransitionError,
    UnknownStateError,
    describe,
    resolve_transition,
)
from app.services.tenant_readiness import Readiness, evaluate

logger = logging.getLogger(__name__)


class LifecycleServiceError(Exception):
    """Base class for lifecycle service failures."""


class TenantNotFoundError(LifecycleServiceError):
    """No such institution."""


class ReadinessNotMetError(LifecycleServiceError):
    """The readiness gate did not pass, so the move is refused."""

    def __init__(self, message: str, readiness: Any = None) -> None:
        super().__init__(message)
        self.readiness = readiness


class ExitGateError(LifecycleServiceError):
    """The offboarding gate did not pass."""


class PurgeRefusedError(LifecycleServiceError):
    """The purge was refused. The data stays."""


# ── reading ───────────────────────────────────────────────────────────────


async def _load(session: AsyncSession, institution_id: str):
    from app.models.institution import Institution

    inst = await session.get(Institution, institution_id)
    if inst is None:
        raise TenantNotFoundError(f"No institution {institution_id!r}.")
    return inst


async def get_state(session: AsyncSession, institution_id: str) -> str:
    """The tenant's current lifecycle state."""
    inst = await _load(session, institution_id)
    state = str(inst.status)
    if state not in LIFECYCLE_STATES:
        # A row in a state the machine does not know about is a data
        # problem, not a normal condition. Say so loudly rather than
        # guessing.
        raise UnknownStateError(
            f"Institution {institution_id!r} has status {state!r}, which is "
            f"not a lifecycle state. Known: {', '.join(LIFECYCLE_STATES)}."
        )
    return state


async def readiness(session: AsyncSession, institution_id: str) -> Readiness:
    """The readiness gate's verdict for this tenant."""
    await _load(session, institution_id)
    return await evaluate(session, institution_id)


async def status_report(session: AsyncSession, institution_id: str) -> dict[str, Any]:
    """Everything the platform console needs about one tenant's lifecycle."""
    inst = await _load(session, institution_id)
    state = str(inst.status)
    gate = await evaluate(session, institution_id)
    transitions = sorted(
        (
            t
            for (from_state, _action), t in TRANSITIONS.items()
            if from_state == state
        ),
        key=lambda t: t.action,
    )
    return {
        "institution_id": institution_id,
        "name": inst.name,
        "slug": inst.slug,
        "state": state,
        "live": state == LIVE_STATE,
        "legal_actions": [
            {
                "action": t.action,
                "label": t.label,
                "to_state": t.to_state,
                "requires_readiness": t.requires_readiness,
                "requires_reason": t.requires_reason,
            }
            for t in transitions
        ],
        "readiness": gate.as_dict(),
        "created_at": inst.created_at.isoformat() if inst.created_at else None,
        "updated_at": inst.updated_at.isoformat() if inst.updated_at else None,
    }


def machine() -> dict[str, Any]:
    """The state machine as data."""
    return describe()


# ── the exit gate ─────────────────────────────────────────────────────────
# Offboarding is a sequence, and the archive is the last step of it.


async def _last_audit(
    session: AsyncSession, institution_id: str, action: str
) -> Any:
    """The most recent platform-ledger row with this action."""
    from app.models.platform_audit import PlatformAuditEvent

    return (
        await session.execute(
            select(PlatformAuditEvent)
            .where(
                PlatformAuditEvent.institution_id == institution_id,
                PlatformAuditEvent.action == action,
            )
            .order_by(PlatformAuditEvent.created_at.desc())
            .limit(1)
        )
    ).scalars().first()


async def _last_exit_began(session: AsyncSession, institution_id: str) -> Any:
    """The moment offboarding started, or None.

    The transition is recorded as a `TENANT_TRANSITION` whose detail names
    the action. The detail column is JSON, and querying inside it is
    dialect-specific, so the rows are filtered in Python: a tenant has a
    handful of ledger rows, not thousands.
    """
    from app.models.platform_audit import PlatformAuditEvent

    rows = (
        await session.execute(
            select(PlatformAuditEvent)
            .where(
                PlatformAuditEvent.institution_id == institution_id,
                PlatformAuditEvent.action == "TENANT_TRANSITION",
            )
            .order_by(PlatformAuditEvent.created_at.desc())
        )
    ).scalars().all()
    for row in rows:
        detail = row.detail or {}
        if isinstance(detail, dict) and detail.get("action") == "begin_exit":
            return row
    return None


async def _has_open_support(session: AsyncSession, institution_id: str) -> bool:
    """Whether a support session is open for this tenant.

    A school cannot be archived out from under an open support session:
    the operator is mid-conversation with somebody.
    """
    import json

    from app.models.platform_audit import PlatformAuditEvent
    from app.models.support_session import PlatformSupportSession

    # Support requests/approvals live in their own table. Anything that has
    # not been closed is open, whether it is still pending tenant approval
    # or already active.
    open_sessions = await session.scalar(
        select(func.count())
        .select_from(PlatformSupportSession)
        .where(
            PlatformSupportSession.institution_id == institution_id,
            PlatformSupportSession.status != "CLOSED",
        )
    )
    if open_sessions:
        return True

    rows = (
        await session.execute(
            select(
                PlatformAuditEvent.id,
                PlatformAuditEvent.action,
                PlatformAuditEvent.detail,
                PlatformAuditEvent.created_at,
            )
            .where(
                PlatformAuditEvent.institution_id == institution_id,
                PlatformAuditEvent.action.in_(("SUPPORT_OPENED", "SUPPORT_CLOSED")),
            )
            .order_by(PlatformAuditEvent.created_at.desc())
        )
    ).all()
    closed: set[str] = set()
    for _id, action, detail, _at in rows:
        if action != "SUPPORT_CLOSED":
            continue
        payload = detail if isinstance(detail, dict) else json.loads(detail or "{}")
        sid = payload.get("session_id")
        if sid:
            closed.add(str(sid))
    # An open that was never closed blocks the exit. Older close rows were
    # written without a tenant, so match them by session_id as well.
    for event_id, action, _detail, _at in rows:
        if action == "SUPPORT_OPENED" and event_id not in closed:
            return True
    return False


async def exit_gate(
    session: AsyncSession, institution_id: str, *, now: datetime | None = None
) -> dict[str, Any]:
    """Whether the tenant may be archived.

    Three conditions, all of which exist to protect the school:

    - the data has been exported, so the school has a copy;
    - the retention promise has been observed, so a school that pays for
      a year of records still has them;
    - no support session is open.
    """
    from app.services.tenant_readiness import _setting

    moment = now or datetime.now(UTC)
    retention_days = await _setting(session, institution_id, "tenant_exit_retention_days")
    retention_days = 90 if retention_days is None else int(retention_days)

    exported = await _last_audit(session, institution_id, "TENANT_EXPORTED")
    began = await _last_exit_began(session, institution_id)
    support_open = await _has_open_support(session, institution_id)

    checks: list[dict[str, Any]] = []

    # Zero retention means the school asked for no retention, so there is
    # nothing to wait for and nothing that must be exported first.
    if retention_days == 0:
        checks.append(
            {
                "key": "export",
                "passed": True,
                "detail": "the tenant asked for no retention, so no export is required",
            }
        )
        checks.append(
            {
                "key": "retention",
                "passed": True,
                "detail": "no retention period to observe",
            }
        )
    else:
        checks.append(
            {
                "key": "export",
                "passed": exported is not None,
                "detail": (
                    "the tenant's data has been exported"
                    if exported is not None
                    else "the tenant's data has not been exported yet"
                ),
            }
        )
        if began is None:
            checks.append(
                {
                    "key": "retention",
                    "passed": False,
                    "detail": "the offboarding has not been started, so the retention period has not begun",
                }
            )
        else:
            began_at = began.created_at
            if began_at.tzinfo is None:
                began_at = began_at.replace(tzinfo=UTC)
            elapsed = moment - began_at
            due = began_at + timedelta(days=retention_days)
            checks.append(
                {
                    "key": "retention",
                    "passed": elapsed >= timedelta(days=retention_days),
                    "detail": (
                        f"{retention_days} day(s) promised; {elapsed.days} elapsed; "
                        f"the data may be released on {due.date().isoformat()}"
                    ),
                }
            )

    checks.append(
        {
            "key": "support",
            "passed": not support_open,
            "detail": (
                "a support session is open for this tenant"
                if support_open
                else "no support session is open"
            ),
        }
    )

    passed = all(c["passed"] for c in checks)
    return {
        "passed": passed,
        "checks": checks,
        "retention_days": retention_days,
        "exported": exported is not None,
        "exported_at": exported.created_at.isoformat() if exported is not None else None,
        "offboarding_started_at": began.created_at.isoformat() if began is not None else None,
    }


# ── moving ────────────────────────────────────────────────────────────────


async def transition(
    session: AsyncSession,
    *,
    institution_id: str,
    action: str,
    actor_id: str,
    actor_email: str | None = None,
    reason: str | None = None,
    allow_unready: bool = False,
) -> dict[str, Any]:
    """Move a tenant to the next state, if the machine allows it.

    Raises IllegalTransitionError for an undeclared move, ReadinessNotMetError
    when a gated move's gate has not passed, and LifecycleServiceError when a
    move that needs a reason was given none.

    The move, the reason and the gate's verdict are all written to the
    platform ledger before the transaction commits.
    """
    from app.modules.platform.service import record_audit

    inst = await _load(session, institution_id)
    current = str(inst.status)
    move = resolve_transition(current, action)

    if move.requires_reason and not (reason or "").strip():
        raise LifecycleServiceError(
            f"The {action!r} move requires a reason. "
            f"Legal moves from {current!r}: "
            + ", ".join(sorted(a for (s, a) in TRANSITIONS if s == current))
            + "."
        )

    detail: dict[str, Any] = {
        "from": current,
        "action": action,
        "to": move.to_state,
        "label": move.label,
    }
    if reason:
        detail["reason"] = reason.strip()

    # The gate.
    if move.requires_readiness and not allow_unready:
        if action == "complete_exit":
            exit_checks = await exit_gate(session, institution_id)
            if not exit_checks["passed"]:
                failures = "; ".join(
                    f"{c['key']}: {c['detail']}"
                    for c in exit_checks["checks"]
                    if not c["passed"]
                )
                raise ExitGateError(
                    f"The tenant cannot be archived yet. {failures}."
                )
            detail["exit_gate"] = {
                c["key"]: c["passed"] for c in exit_checks["checks"]
            }
        else:
            # `activate` and `resume` both go live, and both are gated on
            # the tenant actually being ready. A tenant that was ready when
            # it was suspended is still ready when it is resumed, so the
            # gate costs nothing in the normal case - but if something was
            # lost while the tenant was off, it says so instead of letting
            # a broken tenant back into service.
            gate = await evaluate(session, institution_id)
            if not gate.ready:
                blockers = ", ".join(s.key for s in gate.blockers)
                raise ReadinessNotMetError(
                    f"The tenant cannot go live yet. Outstanding: {blockers}. "
                    + " ".join(
                        f"{s.key}: {s.detail}." for s in gate.blockers
                    ),
                    readiness=gate,
                )
            detail["readiness"] = gate.as_dict()["summary"]

    inst.status = move.to_state
    inst.updated_at = datetime.now(UTC)

    await record_audit(
        session,
        actor_id=actor_id,
        actor_email=actor_email,
        institution_id=institution_id,
        action="TENANT_TRANSITION",
        detail=detail,
    )
    return {
        "institution_id": institution_id,
        "from_state": current,
        "action": action,
        "to_state": move.to_state,
        "label": move.label,
        "reason": reason,
        "detail": detail,
    }


# ── the exit path ─────────────────────────────────────────────────────────


async def build_export(
    session: AsyncSession, institution_id: str
) -> dict[str, Any]:
    """A manifest of everything this tenant owns.

    This is the artefact the school keeps. It is a **manifest** - the
    row counts and the shape of the data - not a full dump: the dump is a
    separate, deliberate operation (a database-level export), and pretending
    a JSON manifest is a backup would be a lie.

    What it does give is the thing that matters for an exit: an
    unambiguous, per-table account of what was removed, recorded at the
    moment of removal.
    """
    from app.models.base import Base

    inst = await _load(session, institution_id)

    tables: list[dict[str, Any]] = []
    for table in Base.metadata.tables.values():
        if "institution_id" not in table.c:
            continue
        try:
            count = await session.scalar(
                select(func.count()).select_from(table).where(
                    table.c.institution_id == institution_id
                )
            )
        except Exception as exc:
            logger.warning("export count failed for %s: %s", table.name, exc)
            continue
        if count:
            tables.append({"table": table.name, "rows": int(count)})

    total = sum(t["rows"] for t in tables)
    return {
        "institution_id": institution_id,
        # The tenant's own row has no `institution_id` column - it IS the
        # tenant - so it is named explicitly rather than counted with the
        # rest. A manifest that omitted the tenant's own identity would be
        # a strange thing to hand a school.
        "institution": {
            "id": inst.id,
            "name": inst.name,
            "slug": inst.slug,
            "timezone": inst.timezone,
            "status": inst.status,
        },
        "generated_at": datetime.now(UTC).isoformat(),
        "tables": sorted(tables, key=lambda t: t["table"]),
        "total_rows": total,
        "note": (
            "A manifest of the tenant's data, not a backup. The school's "
            "own export is a deliberate, separate operation."
        ),
    }


async def record_export(
    session: AsyncSession,
    *,
    institution_id: str,
    actor_id: str,
    actor_email: str | None = None,
) -> dict[str, Any]:
    """Produce the manifest and record that it was produced."""
    from app.modules.platform.service import record_audit

    manifest = await build_export(session, institution_id)
    await record_audit(
        session,
        actor_id=actor_id,
        actor_email=actor_email,
        institution_id=institution_id,
        action="TENANT_EXPORTED",
        detail={
            "total_rows": manifest["total_rows"],
            "tables": len(manifest["tables"]),
            "generated_at": manifest["generated_at"],
        },
    )
    return manifest


async def set_archetype(
    session: AsyncSession,
    *,
    institution_id: str,
    archetype: str,
    actor_id: str,
    actor_email: str | None = None,
) -> dict[str, Any]:
    """Choose the tenant's archetype preset.

    An archetype is a seed preset - default hierarchy, grids, policies -
    never a code path. Storing it as a typed setting means it is
    discoverable, validated and reportable, and it cannot be a per-school
    env var (CONTEXT.md rule 6).
    """
    from app.core.settings import set_setting
    from app.core.tenancy.context import tenant_scope
    from app.modules.platform.service import record_audit

    if archetype not in ARCHETYPES:
        raise LifecycleServiceError(
            f"{archetype!r} is not an archetype. Known: {', '.join(ARCHETYPES)}."
        )
    from app.core.institution_identity import (
        IdentityMismatchError,
        assert_identity_agreement,
    )

    try:
        await assert_identity_agreement(
            session, institution_id, archetype=archetype
        )
    except IdentityMismatchError as exc:
        raise LifecycleServiceError(str(exc)) from exc
    await _load(session, institution_id)

    # The platform operator is not the tenant, but this write IS tenant
    # data, so it runs with that one tenant on the stack: every scoped
    # query in the settings service then names exactly this institution.
    with tenant_scope(institution_id, role="super_admin", status="platform"):
        await set_setting(
            "tenant_archetype",
            archetype,
            scope_type="institution",
            actor_id=actor_id,
            session=session,
        )
    await record_audit(
        session,
        actor_id=actor_id,
        actor_email=actor_email,
        institution_id=institution_id,
        action="TENANT_ARCHETYPE",
        detail={"archetype": archetype},
    )
    return {"institution_id": institution_id, "archetype": archetype}


__all__ = [
    "ExitGateError",
    "IllegalTransitionError",
    "LifecycleServiceError",
    "PurgeRefusedError",
    "ReadinessNotMetError",
    "TenantNotFoundError",
    "UnknownStateError",
    "build_export",
    "exit_gate",
    "get_state",
    "machine",
    "readiness",
    "record_export",
    "set_archetype",
    "status_report",
    "transition",
]
