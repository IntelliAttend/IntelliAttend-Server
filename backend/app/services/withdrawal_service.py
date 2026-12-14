"""WithdrawalService - the last spine stage before exit.

A student is withdrawn: removed, expelled, finished, or moved to another
institution. The flow (``student.withdrawal``) was seeded with the other
student-lifecycle flows; this is its record.

The cascade is the same shape as a promotion, but downwards: the enrolments
close, and the student's academic life in this institution ends.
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
from app.models.withdrawal import StudentWithdrawal

logger = logging.getLogger(__name__)

WORKFLOW_CODE = "student.withdrawal"


class WithdrawalError(Exception):
    """Base class for withdrawal failures."""


class WithdrawalNotFoundError(WithdrawalError):
    """No withdrawal matched."""


class WithdrawalStateError(WithdrawalError):
    """The operation is not legal in the current state."""


class WithdrawalService:
    """Stateless helpers over the withdrawal table."""

    @staticmethod
    async def request(
        *,
        student_id: str,
        category: str = "other",
        reason: str | None = None,
        last_day: str | None = None,
        requested_by: str | None = None,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        if session is not None:
            return await WithdrawalService._request_in(
                session,
                student_id=student_id,
                category=category,
                reason=reason,
                last_day=last_day,
                requested_by=requested_by,
            )
        factory = get_session_factory()
        async with factory() as own:
            out = await WithdrawalService._request_in(
                own,
                student_id=student_id,
                category=category,
                reason=reason,
                last_day=last_day,
                requested_by=requested_by,
            )
            await own.commit()
            return out

    @staticmethod
    async def _request_in(
        session: AsyncSession,
        *,
        student_id: str,
        category: str,
        reason: str | None,
        last_day: str | None,
        requested_by: str | None,
    ) -> dict[str, Any]:
        from app.models.student_profile import StudentProfile

        profile = (
            await session.execute(
                scope_select(
                    select(StudentProfile).where(StudentProfile.user_id == student_id),
                    StudentProfile,
                )
            )
        ).scalar_one_or_none()
        if profile is None:
            raise WithdrawalNotFoundError(f"No student {student_id!r}")

        open_one = (
            await session.execute(
                scope_select(
                    select(StudentWithdrawal).where(
                        StudentWithdrawal.student_id == student_id,
                        StudentWithdrawal.status.notin_(("withdrawn", "cancelled", "rejected")),
                    ),
                    StudentWithdrawal,
                )
            )
        ).scalars().first()
        if open_one is not None:
            raise WithdrawalStateError(
                f"Student {student_id!r} already has an open withdrawal ({open_one.id})"
            )

        withdrawal = StudentWithdrawal(
            student_id=student_id,
            category=category,
            reason=reason,
            last_day=last_day,
            status="requested",
            workflow_code=WORKFLOW_CODE,
            requested_by=requested_by,
            requested_at=datetime.now(UTC),
        )
        stamp_instance(withdrawal)
        session.add(withdrawal)
        await session.flush()

        instance = await WorkflowEngine.start(
            workflow_code=WORKFLOW_CODE,
            entity_type="student_withdrawal",
            entity_id=withdrawal.id,
            payload={"student_id": student_id, "category": category},
            created_by=requested_by,
            session=session,
        )
        withdrawal.workflow_instance_id = instance["id"]
        await session.flush()
        return {
            "id": withdrawal.id,
            "student_id": student_id,
            "status": withdrawal.status,
            "workflow_instance_id": instance["id"],
        }

    @staticmethod
    async def act(
        withdrawal_id: str,
        action: str,
        *,
        actor_id: str | None = None,
        actor_capabilities: list[str] | None = None,
        comment: str | None = None,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        if session is not None:
            return await WithdrawalService._act_in(
                session,
                withdrawal_id,
                action,
                actor_id=actor_id,
                actor_capabilities=actor_capabilities,
                comment=comment,
            )
        factory = get_session_factory()
        async with factory() as own:
            out = await WithdrawalService._act_in(
                own,
                withdrawal_id,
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
        withdrawal_id: str,
        action: str,
        *,
        actor_id: str | None,
        actor_capabilities: list[str] | None,
        comment: str | None,
    ) -> dict[str, Any]:
        withdrawal = (
            await session.execute(
                scope_select(
                    select(StudentWithdrawal).where(StudentWithdrawal.id == withdrawal_id),
                    StudentWithdrawal,
                )
            )
        ).scalar_one_or_none()
        if withdrawal is None:
            raise WithdrawalNotFoundError(f"No withdrawal {withdrawal_id!r}")
        if not withdrawal.workflow_instance_id:
            raise WithdrawalStateError("The withdrawal has no workflow instance")

        result = await WorkflowEngine.act(
            instance_id=withdrawal.workflow_instance_id,
            action=action,
            actor_id=actor_id,
            actor_capabilities=actor_capabilities,
            comment=comment,
            session=session,
        )
        withdrawal.status = result["state"]
        await session.flush()

        if result["state"] == "withdrawn":
            await Outbox.publish_and_dispatch(
                session,
                event_type="student.withdrawn",
                aggregate_type="student_withdrawal",
                aggregate_id=withdrawal.id,
                payload={
                    "withdrawal_id": withdrawal.id,
                    "student_id": withdrawal.student_id,
                    "category": withdrawal.category,
                },
                dedupe_key=f"student.withdrawn:{withdrawal.id}",
            )
        return {
            "id": withdrawal.id,
            "status": withdrawal.status,
            "action": action,
            "from_state": result["from_state"],
            "to_state": result["to_state"],
        }

    @staticmethod
    async def apply(
        withdrawal_id: str,
        *,
        actor_id: str | None = None,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        """Close the student's enrolments. Called by the event subscriber."""
        if session is not None:
            return await WithdrawalService._apply_in(session, withdrawal_id, actor_id)
        factory = get_session_factory()
        async with factory() as own:
            out = await WithdrawalService._apply_in(own, withdrawal_id, actor_id)
            await own.commit()
            return out

    @staticmethod
    async def _apply_in(
        session: AsyncSession, withdrawal_id: str, actor_id: str | None
    ) -> dict[str, Any]:
        from app.models.enrollment import Enrollment

        withdrawal = (
            await session.execute(
                scope_select(
                    select(StudentWithdrawal).where(StudentWithdrawal.id == withdrawal_id),
                    StudentWithdrawal,
                )
            )
        ).scalar_one_or_none()
        if withdrawal is None:
            raise WithdrawalNotFoundError(f"No withdrawal {withdrawal_id!r}")
        if withdrawal.applied_at is not None:
            return {
                "id": withdrawal.id,
                "status": withdrawal.status,
                "already_applied": True,
            }

        enrolments = list(
            (
                await session.execute(
                    scope_select(
                        select(Enrollment).where(
                            Enrollment.student_id == withdrawal.student_id,
                            Enrollment.status == "active",
                        ),
                        Enrollment,
                    )
                )
            )
            .scalars()
            .all()
        )
        for enrolment in enrolments:
            enrolment.status = "withdrawn"
            enrolment.dropped_at = datetime.now(UTC)

        withdrawal.applied_at = datetime.now(UTC)
        withdrawal.applied_by = actor_id
        withdrawal.status = "withdrawn"
        await session.flush()
        logger.info("student %s withdrawn", withdrawal.student_id)
        return {
            "id": withdrawal.id,
            "status": "withdrawn",
            "student_id": withdrawal.student_id,
            "enrolments_closed": len(enrolments),
        }

    @staticmethod
    async def list_requests(
        session: AsyncSession, *, status: str | None = None, limit: int = 200
    ) -> list[dict[str, Any]]:
        """Withdrawal requests for the operator queue, tenant-scoped."""
        stmt = scope_select(select(StudentWithdrawal), StudentWithdrawal)
        if status:
            stmt = stmt.where(StudentWithdrawal.status == status)
        rows = (
            await session.execute(
                stmt.order_by(StudentWithdrawal.requested_at.desc()).limit(limit)
            )
        ).scalars().all()
        return [
            {
                "id": r.id,
                "student_id": r.student_id,
                "category": r.category,
                "status": r.status,
                "reason": r.reason,
                "last_day": r.last_day,
                "workflow_instance_id": r.workflow_instance_id,
                "requested_by": r.requested_by,
                "requested_at": r.requested_at.isoformat() if r.requested_at else None,
                "applied_at": r.applied_at.isoformat() if r.applied_at else None,
            }
            for r in rows
        ]

    @staticmethod
    async def list_for_student(
        session: AsyncSession, student_id: str
    ) -> list[dict[str, Any]]:
        rows = (
            await session.execute(
                scope_select(
                    select(StudentWithdrawal)
                    .where(StudentWithdrawal.student_id == student_id)
                    .order_by(StudentWithdrawal.requested_at.desc()),
                    StudentWithdrawal,
                )
            )
        ).scalars().all()
        return [
            {
                "id": r.id,
                "category": r.category,
                "status": r.status,
                "reason": r.reason,
                "requested_at": r.requested_at.isoformat() if r.requested_at else None,
            }
            for r in rows
        ]


__all__ = [
    "WithdrawalError",
    "WithdrawalNotFoundError",
    "WithdrawalService",
    "WithdrawalStateError",
    "WORKFLOW_CODE",
]
