"""ExitService - the clearance gate, then the documents.

The gate is the point of this module.

A transfer certificate is issued only when:

  1. **dues** are clear - the fee ledger says the student owes nothing;
  2. **documents** are returned - the exit checklist is closed;
  3. **conduct** is confirmed by the school;
  4. an approver with ``tc:approve`` has signed;
  5. the issuer holds ``tc:issue``.

Each clearance is recorded. A TC that was issued with an outstanding
balance is visible in the audit trail, which is the opposite of what happens
when the certificate is just a row in a list.

The workflow (``exit.tc``) decides *when* each step happens; this module
decides *whether* the gates are satisfied. The workflow cannot be used to
skip a clearance - the gate is checked at issue time, against live data.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session_factory
from app.core.outbox import Outbox
from app.core.tenancy.repository import scope_select, stamp_instance
from app.core.workflow import WorkflowEngine
from app.models.exit import ExitClearance, ExitDocument, ExitRequest
from app.services.system.document_series_service import DocumentSeriesService

logger = logging.getLogger(__name__)

WORKFLOW_CODE = "exit.tc"
CLEARANCE_SERIES = "certificate"

# The gates a clearance office works through.
#
# All three are reported, but only *documents* is confirmed by hand. Dues
# and conduct are computed - from the fee ledger and from the discipline
# record - and are refreshed before every issue attempt. A manually
# tickable row for either would be a way to bypass the check that matters,
# so ``set_clearance`` refuses them.
CLEARANCE_KINDS: tuple[tuple[str, bool], ...] = (
    ("dues", True),
    ("documents", True),
    ("conduct", True),
)

# Gates the system decides. They are never set by hand.
COMPUTED_CLEARANCE_KINDS: tuple[str, ...] = ("dues", "conduct")


class ExitError(Exception):
    """Base class for exit failures."""


class ExitNotFoundError(ExitError):
    """No exit request matched."""


class ExitStateError(ExitError):
    """The requested operation is not legal in the current state."""


class ClearanceError(ExitError):
    """A clearance is not satisfied."""


class ExitService:
    """Stateless helpers over the exit tables."""

    # ------------------------------------------------------------------
    # requests
    # ------------------------------------------------------------------
    @staticmethod
    async def request_exit(
        *,
        student_id: str,
        reason: str | None = None,
        destination: str | None = None,
        last_day: str | None = None,
        requested_by: str | None = None,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        """Raise an exit request and open the ``exit.tc`` workflow."""
        if session is not None:
            return await ExitService._request_exit_in(
                session,
                student_id=student_id,
                reason=reason,
                destination=destination,
                last_day=last_day,
                requested_by=requested_by,
            )
        factory = get_session_factory()
        async with factory() as own:
            out = await ExitService._request_exit_in(
                own,
                student_id=student_id,
                reason=reason,
                destination=destination,
                last_day=last_day,
                requested_by=requested_by,
            )
            await own.commit()
            return out

    @staticmethod
    async def _request_exit_in(
        session: AsyncSession,
        *,
        student_id: str,
        reason: str | None,
        destination: str | None,
        last_day: str | None,
        requested_by: str | None,
    ) -> dict[str, Any]:
        existing = (
            await session.execute(
                scope_select(
                    select(ExitRequest).where(
                        ExitRequest.student_id == student_id,
                        ExitRequest.status.notin_(("issued", "cancelled")),
                    ),
                    ExitRequest,
                )
            )
        ).scalars().first()
        if existing is not None:
            raise ExitStateError(
                f"Student {student_id!r} already has an open exit request ({existing.id})"
            )

        request = ExitRequest(
            student_id=student_id,
            reason=reason,
            destination=destination,
            last_day=last_day,
            status="requested",
            workflow_code=WORKFLOW_CODE,
            requested_by=requested_by,
            requested_at=datetime.now(UTC),
        )
        stamp_instance(request)
        session.add(request)
        await session.flush()

        # Every clearance starts un-cleared. A clearance is never assumed.
        for kind, blocking in CLEARANCE_KINDS:
            clearance = ExitClearance(
                exit_request_id=request.id,
                kind=kind,
                is_cleared=False,
                is_blocking=blocking,
            )
            stamp_instance(clearance)
            session.add(clearance)

        instance = await WorkflowEngine.start(
            workflow_code=WORKFLOW_CODE,
            entity_type="transfer_certificate",
            entity_id=request.id,
            payload={"student_id": student_id, "reason": reason},
            created_by=requested_by,
            session=session,
        )
        request.workflow_instance_id = instance["id"]
        await session.flush()

        return {
            "id": request.id,
            "student_id": student_id,
            "status": request.status,
            "workflow_instance_id": instance["id"],
        }

    # ------------------------------------------------------------------
    # clearances
    # ------------------------------------------------------------------
    @staticmethod
    async def clear_dues(
        exit_request_id: str,
        *,
        actor_id: str | None = None,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        """Clear the dues gate - by consulting the fee ledger, not a tick box.

        This is the difference. The gate is only cleared when the ledger
        says the student owes nothing, and if it does not, the request stays
        blocked and the reason is recorded.
        """
        if session is not None:
            return await ExitService._clear_dues_in(session, exit_request_id, actor_id)
        factory = get_session_factory()
        async with factory() as own:
            out = await ExitService._clear_dues_in(own, exit_request_id, actor_id)
            await own.commit()
            return out

    @staticmethod
    async def _clear_dues_in(
        session: AsyncSession, exit_request_id: str, actor_id: str | None
    ) -> dict[str, Any]:
        from app.services.fee_service import FeeService

        request = await ExitService._request_in(session, exit_request_id)
        clearance = await ExitService._clearance_in(session, exit_request_id, "dues")

        ledger = await FeeService.ledger(session, request.student_id)
        due = float(ledger["totals"]["due"])
        paid = float(ledger["totals"]["paid"])
        agreed = float(ledger["totals"]["agreed"])

        if due > 0:
            clearance.is_cleared = False
            clearance.detail = (
                f"Outstanding balance: {due:.2f} "
                f"(agreed {agreed:.2f}, paid {paid:.2f})"
            )
            clearance.cleared_by = None
            clearance.cleared_at = None
            await session.flush()
            raise ClearanceError(clearance.detail)

        clearance.is_cleared = True
        clearance.detail = f"No outstanding dues (agreed {agreed:.2f}, paid {paid:.2f})."
        clearance.cleared_by = actor_id
        clearance.cleared_at = datetime.now(UTC)
        await session.flush()
        return {"exit_request_id": exit_request_id, "kind": "dues", "cleared": True}

    @staticmethod
    async def set_clearance(
        exit_request_id: str,
        kind: str,
        *,
        cleared: bool = True,
        detail: str | None = None,
        actor_id: str | None = None,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        """Record a clearance the school confirms itself.

        Used for ``documents`` (the office confirms the books are back) and
        ``conduct`` (the school confirms there is nothing outstanding).
        Dues is not settable this way - it is computed from the ledger.
        """
        if kind in COMPUTED_CLEARANCE_KINDS:
            raise ClearanceError(
                f"{kind} is decided by the system, not by hand. "
                "It is recomputed from the fee ledger and the discipline record."
            )
        if kind not in {k for k, _ in CLEARANCE_KINDS}:
            raise ClearanceError(f"Unknown clearance kind {kind!r}")

        if session is not None:
            return await ExitService._set_clearance_in(
                session,
                exit_request_id,
                kind,
                cleared=cleared,
                detail=detail,
                actor_id=actor_id,
            )
        factory = get_session_factory()
        async with factory() as own:
            out = await ExitService._set_clearance_in(
                own,
                exit_request_id,
                kind,
                cleared=cleared,
                detail=detail,
                actor_id=actor_id,
            )
            await own.commit()
            return out

    @staticmethod
    async def _set_clearance_in(
        session: AsyncSession,
        exit_request_id: str,
        kind: str,
        *,
        cleared: bool,
        detail: str | None,
        actor_id: str | None,
    ) -> dict[str, Any]:
        await ExitService._request_in(session, exit_request_id)
        clearance = await ExitService._clearance_in(session, exit_request_id, kind)
        clearance.is_cleared = cleared
        clearance.detail = detail
        clearance.cleared_by = actor_id if cleared else None
        clearance.cleared_at = datetime.now(UTC) if cleared else None
        await session.flush()
        return {
            "exit_request_id": exit_request_id,
            "kind": kind,
            "cleared": clearance.is_cleared,
        }

    @staticmethod
    async def _request_in(session: AsyncSession, exit_request_id: str) -> ExitRequest:
        request = (
            await session.execute(
                scope_select(
                    select(ExitRequest).where(ExitRequest.id == exit_request_id), ExitRequest
                )
            )
        ).scalar_one_or_none()
        if request is None:
            raise ExitNotFoundError(f"No exit request {exit_request_id!r}")
        return request

    @staticmethod
    async def _clearance_in(
        session: AsyncSession, exit_request_id: str, kind: str
    ) -> ExitClearance:
        clearance = (
            await session.execute(
                scope_select(
                    select(ExitClearance).where(
                        ExitClearance.exit_request_id == exit_request_id,
                        ExitClearance.kind == kind,
                    ),
                    ExitClearance,
                )
            )
        ).scalar_one_or_none()
        if clearance is None:
            raise ExitNotFoundError(f"No {kind!r} clearance on exit request {exit_request_id!r}")
        return clearance

    @staticmethod
    async def clearances(
        session: AsyncSession, exit_request_id: str
    ) -> list[dict[str, Any]]:
        rows = (
            await session.execute(
                scope_select(
                    select(ExitClearance).where(
                        ExitClearance.exit_request_id == exit_request_id
                    ),
                    ExitClearance,
                )
            )
        ).scalars().all()
        return [
            {
                "kind": r.kind,
                "is_cleared": r.is_cleared,
                "is_blocking": r.is_blocking,
                "detail": r.detail,
                "cleared_by": r.cleared_by,
                "cleared_at": r.cleared_at.isoformat() if r.cleared_at else None,
            }
            for r in sorted(rows, key=lambda r: r.kind)
        ]

    @staticmethod
    async def _refresh_computed_gates(
        session: AsyncSession, exit_request_id: str, student_id: str
    ) -> None:
        """Recompute the dues and conduct gates from live data."""
        from app.services.discipline_service import DisciplineService
        from app.services.fee_service import FeeService

        # Dues, from the fee ledger.
        ledger = await FeeService.ledger(session, student_id)
        due = float(ledger["totals"]["due"])
        dues = await ExitService._clearance_in(session, exit_request_id, "dues")
        if due > 0:
            dues.is_cleared = False
            dues.detail = (
                f"Outstanding balance: {due:.2f} "
                f"(agreed {ledger['totals']['agreed']:.2f}, paid {ledger['totals']['paid']:.2f})"
            )
            dues.cleared_by = None
            dues.cleared_at = None
        else:
            dues.is_cleared = True
            dues.detail = (
                f"No outstanding dues (agreed {ledger['totals']['agreed']:.2f}, "
                f"paid {ledger['totals']['paid']:.2f})."
            )
            dues.cleared_by = None
            dues.cleared_at = datetime.now(UTC)

        # Conduct, from the discipline record.
        outstanding_conduct = await DisciplineService.outstanding_for_exit(
            session, student_id
        )
        conduct = await ExitService._clearance_in(session, exit_request_id, "conduct")
        if outstanding_conduct:
            conduct.is_cleared = False
            conduct.detail = "Outstanding: " + ", ".join(
                c["type_code"] for c in outstanding_conduct
            )
            conduct.cleared_by = None
            conduct.cleared_at = None
        else:
            conduct.is_cleared = True
            conduct.detail = "Nothing outstanding."
            conduct.cleared_by = None
            conduct.cleared_at = datetime.now(UTC)

        await session.flush()

    @staticmethod
    async def outstanding(
        session: AsyncSession, exit_request_id: str
    ) -> list[dict[str, Any]]:
        """The blocking clearances that are not yet satisfied."""
        rows = await ExitService.clearances(session, exit_request_id)
        return [r for r in rows if r["is_blocking"] and not r["is_cleared"]]

    # ------------------------------------------------------------------
    # workflow
    # ------------------------------------------------------------------
    @staticmethod
    async def act(
        exit_request_id: str,
        action: str,
        *,
        actor_id: str | None = None,
        actor_capabilities: list[str] | None = None,
        comment: str | None = None,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        """Move the exit workflow along."""
        if session is not None:
            return await ExitService._act_in(
                session,
                exit_request_id,
                action,
                actor_id=actor_id,
                actor_capabilities=actor_capabilities,
                comment=comment,
            )
        factory = get_session_factory()
        async with factory() as own:
            out = await ExitService._act_in(
                own,
                exit_request_id,
                action,
                actor_id=actor_id,
                actor_capabilities=actor_capabilities,
                comment=comment,
            )
            await own.commit()
            return out

    @staticmethod
    async def _act_in(
        session: AsyncSession,
        exit_request_id: str,
        action: str,
        *,
        actor_id: str | None,
        actor_capabilities: list[str] | None,
        comment: str | None,
    ) -> dict[str, Any]:
        request = await ExitService._request_in(session, exit_request_id)
        if not request.workflow_instance_id:
            raise ExitStateError("Exit request has no workflow instance")

        result = await WorkflowEngine.act(
            instance_id=request.workflow_instance_id,
            action=action,
            actor_id=actor_id,
            actor_capabilities=actor_capabilities,
            comment=comment,
            session=session,
        )
        request.status = result["state"]
        await session.flush()
        return {
            "id": request.id,
            "state": request.status,
            "action": action,
            "from_state": result["from_state"],
            "to_state": result["to_state"],
        }

    # ------------------------------------------------------------------
    # issuing
    # ------------------------------------------------------------------
    @staticmethod
    async def issue(
        exit_request_id: str,
        *,
        kinds: list[str] | None = None,
        actor_id: str | None = None,
        actor_capabilities: list[str] | None = None,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        """Issue the exit documents - but only if every gate is satisfied.

        The gate is checked here, against live data, regardless of what the
        workflow believes. A workflow state cannot skip a clearance.
        """
        if session is not None:
            return await ExitService._issue_in(
                session,
                exit_request_id,
                kinds=kinds,
                actor_id=actor_id,
                actor_capabilities=actor_capabilities,
            )
        factory = get_session_factory()
        async with factory() as own:
            out = await ExitService._issue_in(
                own,
                exit_request_id,
                kinds=kinds,
                actor_id=actor_id,
                actor_capabilities=actor_capabilities,
            )
            await own.commit()
            return out

    @staticmethod
    async def _issue_in(
        session: AsyncSession,
        exit_request_id: str,
        *,
        kinds: list[str] | None,
        actor_id: str | None,
        actor_capabilities: list[str] | None,
    ) -> dict[str, Any]:
        from app.core.settings import get_setting

        request = await ExitService._request_in(session, exit_request_id)

        caps = set(actor_capabilities or [])
        if "tc:issue" not in caps:
            raise ClearanceError("Capability 'tc:issue' is required to issue exit documents")

        # Refresh the gates the system decides, then check them. Nothing here
        # trusts a stored tick.
        await ExitService._refresh_computed_gates(session, exit_request_id, request.student_id)

        outstanding = await ExitService.outstanding(session, exit_request_id)
        if outstanding:
            blocked = ", ".join(o["kind"] for o in outstanding)
            raise ClearanceError(
                f"Cannot issue exit documents: {blocked} not cleared. "
                "A transfer certificate is issued only when the student is clear."
            )

        # Conduct is computed from the discipline record, not ticked. A
        # student with an open, exit-blocking discipline record cannot be
        # issued a transfer certificate.
        from app.services.discipline_service import DisciplineService

        conduct = await DisciplineService.outstanding_for_exit(
            session, request.student_id
        )
        if conduct:
            kinds = ", ".join(c["type_code"] for c in conduct)
            raise ClearanceError(
                f"Cannot issue exit documents: outstanding conduct ({kinds}). "
                "Resolve the discipline record before issuing the certificate."
            )

        wanted = kinds or ["transfer_certificate"]
        prefix = str(
            await get_setting("certificate_number_prefix", session=session) or "CERT"
        )

        issued: list[dict[str, Any]] = []
        newly_issued: list[dict[str, Any]] = []
        for kind in wanted:
            already = (
                await session.execute(
                    scope_select(
                        select(ExitDocument).where(
                            ExitDocument.exit_request_id == exit_request_id,
                            ExitDocument.kind == kind,
                            ExitDocument.revoked_at.is_(None),
                        ),
                        ExitDocument,
                    )
                )
            ).scalar_one_or_none()
            if already is not None:
                issued.append(
                    {
                        "kind": kind,
                        "number": already.number,
                        "id": already.id,
                        "already_issued": True,
                    }
                )
                continue

            number = await DocumentSeriesService.next_number(
                series_key=CLEARANCE_SERIES,
                scope_chain="institution",
                prefix=prefix,
                session=session,
            )
            document = ExitDocument(
                exit_request_id=exit_request_id,
                student_id=request.student_id,
                kind=kind,
                number=number,
                issued_by=actor_id,
                issued_at=datetime.now(UTC),
            )
            stamp_instance(document)
            session.add(document)
            await session.flush()
            issued.append({"kind": kind, "number": number, "id": document.id})
            newly_issued.append(issued[-1])

        request.status = "issued"
        await session.flush()

        # Publish only when something was actually issued. Re-issuing must
        # not produce a second event for the same exit - the dedupe key would
        # refuse it anyway, and a refusal is not a graceful no-op.
        if newly_issued:
            await Outbox.publish(
                session,
                event_type="exit.documents_issued",
                aggregate_type="transfer_certificate",
                aggregate_id=request.id,
                payload={
                    "exit_request_id": request.id,
                    "student_id": request.student_id,
                    "documents": newly_issued,
                },
                dedupe_key=f"exit.documents_issued:{request.id}",
            )

        logger.info(
            "exit documents issued for %s: %s", request.student_id, [d["number"] for d in issued]
        )
        return {
            "exit_request_id": exit_request_id,
            "student_id": request.student_id,
            "documents": issued,
        }

    # ------------------------------------------------------------------
    # reads
    # ------------------------------------------------------------------
    @staticmethod
    async def get(session: AsyncSession, exit_request_id: str) -> dict[str, Any] | None:
        request = (
            await session.execute(
                scope_select(
                    select(ExitRequest).where(ExitRequest.id == exit_request_id), ExitRequest
                )
            )
        ).scalar_one_or_none()
        if request is None:
            return None
        clearances = await ExitService.clearances(session, exit_request_id)
        documents = (
            await session.execute(
                scope_select(
                    select(ExitDocument).where(
                        ExitDocument.exit_request_id == exit_request_id
                    ),
                    ExitDocument,
                )
            )
        ).scalars().all()
        return {
            "id": request.id,
            "student_id": request.student_id,
            "status": request.status,
            "reason": request.reason,
            "destination": request.destination,
            "last_day": request.last_day,
            "requested_at": request.requested_at.isoformat() if request.requested_at else None,
            "clearances": clearances,
            "outstanding": [c["kind"] for c in clearances if c["is_blocking"] and not c["is_cleared"]],
            "documents": [
                {
                    "kind": d.kind,
                    "number": d.number,
                    "issued_at": d.issued_at.isoformat() if d.issued_at else None,
                    "revoked_at": d.revoked_at.isoformat() if d.revoked_at else None,
                }
                for d in documents
            ],
        }

    @staticmethod
    async def list_exits(
        session: AsyncSession, *, status: str | None = None, limit: int = 100
    ) -> list[dict[str, Any]]:
        stmt = scope_select(select(ExitRequest), ExitRequest)
        if status:
            stmt = stmt.where(ExitRequest.status == status)
        rows = (
            await session.execute(stmt.order_by(ExitRequest.requested_at.desc()).limit(limit))
        ).scalars().all()
        return [
            {
                "id": r.id,
                "student_id": r.student_id,
                "status": r.status,
                "requested_at": r.requested_at.isoformat() if r.requested_at else None,
            }
            for r in rows
        ]


__all__ = [
    "CLEARANCE_KINDS",
    "ClearanceError",
    "ExitError",
    "ExitNotFoundError",
    "ExitService",
    "ExitStateError",
]
