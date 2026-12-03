"""Progression event subscribers.

The cascades. A promotion is not just a new section - it is a new section,
new enrolments, a new roll number, a new timetable and a new ID card. A
transfer is the same sideways.

Doing that in the request handler would mean every way of promoting a
student - the office screen, a year-end bulk run, an import - had to
re-implement it. So the request publishes one event and this subscriber is
the only place that moves a student.
"""

from __future__ import annotations

import logging

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.outbox import Outbox
from app.models.domain_event import DomainEventRecord
from app.services.progression_service import ProgressionService

logger = logging.getLogger(__name__)


@Outbox.register("student.promoted")
async def on_student_promoted(session: AsyncSession, event: DomainEventRecord) -> None:
    """Move the student into their new class."""
    promotion_id = event.payload.get("promotion_id")
    if not promotion_id:
        return
    try:
        await ProgressionService.apply_promotion(promotion_id, session=session)
    except Exception:
        logger.exception("Promotion %s could not be applied", promotion_id)


@Outbox.register("student.transferred")
async def on_student_transferred(session: AsyncSession, event: DomainEventRecord) -> None:
    """Move the student sideways."""
    transfer_id = event.payload.get("transfer_id")
    if not transfer_id:
        return
    try:
        await ProgressionService.apply_transfer(transfer_id, session=session)
    except Exception:
        logger.exception("Transfer %s could not be applied", transfer_id)


@Outbox.register("exit.documents_issued")
async def on_exit_documents_issued(
    session: AsyncSession, event: DomainEventRecord
) -> None:
    """Write the alumni record when a student leaves.

    The exit stage is the last one that still knows everything about the
    student. Writing the alumni record there means stage 9 is a pure read
    surface later.
    """
    student_id = event.payload.get("student_id")
    if not student_id:
        return
    try:
        await ProgressionService.record_alumnus(
            student_id=student_id,
            exit_request_id=event.payload.get("exit_request_id"),
            session=session,
        )
    except Exception:
        logger.exception("Alumni record could not be written for %s", student_id)


@Outbox.register("student.withdrawn")
async def on_student_withdrawn(session: AsyncSession, event: DomainEventRecord) -> None:
    """Close the student's enrolments."""
    withdrawal_id = event.payload.get("withdrawal_id")
    if not withdrawal_id:
        return
    try:
        from app.services.withdrawal_service import WithdrawalService

        await WithdrawalService.apply(withdrawal_id, session=session)
    except Exception:
        logger.exception("Withdrawal %s could not be applied", withdrawal_id)


def register() -> None:
    """Attach this module's handlers to the Outbox."""
    Outbox.register("student.promoted")(on_student_promoted)
    Outbox.register("student.transferred")(on_student_transferred)
    Outbox.register("student.withdrawn")(on_student_withdrawn)
    Outbox.register("exit.documents_issued")(on_exit_documents_issued)
