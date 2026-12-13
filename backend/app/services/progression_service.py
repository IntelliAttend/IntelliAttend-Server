"""ProgressionService - promotion and mid-course transfer.

The shape is always the same:

    request  ->  workflow  ->  approve  ->  apply

The request and the approval are records. The **apply** is an event, and the
event has subscribers. The request handler never touches the student's
section itself.

Why that matters: a promotion moves a student across section, programme,
enrolments and roll number. If the office clerk's screen did that directly,
then every other way of promoting someone - a bulk year-end run, an import,
an API - would have to re-implement it, and one of them would eventually
forget the enrolments. With one event and one subscriber, there is one
implementation and every path through it is audited.
"""

from __future__ import annotations

import logging
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session_factory
from app.core.outbox import Outbox
from app.core.tenancy.repository import scope_select, stamp_instance
from app.core.workflow import WorkflowEngine
from app.models.progression import AlumniRecord, StudentPromotion, StudentTransfer

logger = logging.getLogger(__name__)

PROMOTION_WORKFLOW = "student.promotion"
TRANSFER_WORKFLOW = "student.transfer"


class ProgressionError(Exception):
    """Base class for progression failures."""


class ProgressionNotFoundError(ProgressionError):
    """No promotion or transfer matched."""


class ProgressionStateError(ProgressionError):
    """The requested operation is not legal in the current state."""


class ProgressionService:
    """Stateless helpers over the progression tables."""

    # ------------------------------------------------------------------
    # promotion
    # ------------------------------------------------------------------
    @staticmethod
    async def request_promotion(
        *,
        student_id: str,
        to_section_id: str | None = None,
        to_programme_id: str | None = None,
        to_academic_year: str | None = None,
        new_roll_number: str | None = None,
        reason: str | None = None,
        requested_by: str | None = None,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        """Propose a promotion for a student."""
        if session is not None:
            return await ProgressionService._request_promotion_in(
                session,
                student_id=student_id,
                to_section_id=to_section_id,
                to_programme_id=to_programme_id,
                to_academic_year=to_academic_year,
                new_roll_number=new_roll_number,
                reason=reason,
                requested_by=requested_by,
            )
        factory = get_session_factory()
        async with factory() as own:
            out = await ProgressionService._request_promotion_in(
                own,
                student_id=student_id,
                to_section_id=to_section_id,
                to_programme_id=to_programme_id,
                to_academic_year=to_academic_year,
                new_roll_number=new_roll_number,
                reason=reason,
                requested_by=requested_by,
            )
            await own.commit()
            return out

    @staticmethod
    async def _request_promotion_in(
        session: AsyncSession,
        *,
        student_id: str,
        to_section_id: str | None,
        to_programme_id: str | None,
        to_academic_year: str | None,
        new_roll_number: str | None,
        reason: str | None,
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
            raise ProgressionNotFoundError(f"No student {student_id!r}")

        open_promotion = (
            await session.execute(
                scope_select(
                    select(StudentPromotion).where(
                        StudentPromotion.student_id == student_id,
                        StudentPromotion.status.notin_(("promoted", "cancelled", "rejected")),
                    ),
                    StudentPromotion,
                )
            )
        ).scalars().first()
        if open_promotion is not None:
            raise ProgressionStateError(
                f"Student {student_id!r} already has an open promotion ({open_promotion.id})"
            )

        promotion = StudentPromotion(
            student_id=student_id,
            from_section_id=profile.section_id,
            from_programme_id=profile.program_id,
            from_academic_year=profile.enrollment_year and f"{profile.enrollment_year}",
            to_section_id=to_section_id,
            to_programme_id=to_programme_id,
            to_academic_year=to_academic_year,
            new_roll_number=new_roll_number,
            status="proposed",
            workflow_code=PROMOTION_WORKFLOW,
            reason=reason,
            requested_by=requested_by,
            requested_at=datetime.now(UTC),
        )
        stamp_instance(promotion)
        session.add(promotion)
        await session.flush()

        instance = await WorkflowEngine.start(
            workflow_code=PROMOTION_WORKFLOW,
            entity_type="student_promotion",
            entity_id=promotion.id,
            payload={
                "student_id": student_id,
                "from_section_id": promotion.from_section_id,
                "to_section_id": to_section_id,
            },
            created_by=requested_by,
            session=session,
        )
        promotion.workflow_instance_id = instance["id"]
        await session.flush()

        return {
            "id": promotion.id,
            "student_id": student_id,
            "status": promotion.status,
            "from_section_id": promotion.from_section_id,
            "to_section_id": to_section_id,
            "workflow_instance_id": instance["id"],
        }

    # ------------------------------------------------------------------
    # transfer
    # ------------------------------------------------------------------
    @staticmethod
    async def request_transfer(
        *,
        student_id: str,
        kind: str = "section",
        to_section_id: str | None = None,
        to_programme_id: str | None = None,
        effective_from: date | None = None,
        reason: str | None = None,
        requested_by: str | None = None,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        """Propose a mid-course change."""
        if kind not in ("section", "programme", "campus", "session"):
            raise ProgressionError(f"Unknown transfer kind {kind!r}")

        if session is not None:
            return await ProgressionService._request_transfer_in(
                session,
                student_id=student_id,
                kind=kind,
                to_section_id=to_section_id,
                to_programme_id=to_programme_id,
                effective_from=effective_from,
                reason=reason,
                requested_by=requested_by,
            )
        factory = get_session_factory()
        async with factory() as own:
            out = await ProgressionService._request_transfer_in(
                own,
                student_id=student_id,
                kind=kind,
                to_section_id=to_section_id,
                to_programme_id=to_programme_id,
                effective_from=effective_from,
                reason=reason,
                requested_by=requested_by,
            )
            await own.commit()
            return out

    @staticmethod
    async def _request_transfer_in(
        session: AsyncSession,
        *,
        student_id: str,
        kind: str,
        to_section_id: str | None,
        to_programme_id: str | None,
        effective_from: date | None,
        reason: str | None,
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
            raise ProgressionNotFoundError(f"No student {student_id!r}")

        transfer = StudentTransfer(
            student_id=student_id,
            kind=kind,
            from_section_id=profile.section_id,
            from_programme_id=profile.program_id,
            to_section_id=to_section_id,
            to_programme_id=to_programme_id,
            effective_from=effective_from,
            status="requested",
            workflow_code=TRANSFER_WORKFLOW,
            reason=reason,
            requested_by=requested_by,
            requested_at=datetime.now(UTC),
        )
        stamp_instance(transfer)
        session.add(transfer)
        await session.flush()

        instance = await WorkflowEngine.start(
            workflow_code=TRANSFER_WORKFLOW,
            entity_type="student_transfer",
            entity_id=transfer.id,
            payload={
                "student_id": student_id,
                "kind": kind,
                "from_section_id": transfer.from_section_id,
                "to_section_id": to_section_id,
            },
            created_by=requested_by,
            session=session,
        )
        transfer.workflow_instance_id = instance["id"]
        await session.flush()

        return {
            "id": transfer.id,
            "student_id": student_id,
            "kind": kind,
            "status": transfer.status,
            "from_section_id": transfer.from_section_id,
            "to_section_id": to_section_id,
            "workflow_instance_id": instance["id"],
        }

    # ------------------------------------------------------------------
    # the workflow
    # ------------------------------------------------------------------
    @staticmethod
    async def act(
        kind: str,
        record_id: str,
        action: str,
        *,
        actor_id: str | None = None,
        actor_capabilities: list[str] | None = None,
        comment: str | None = None,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        """Move a promotion or a transfer along its workflow."""
        if session is not None:
            return await ProgressionService._act_in(
                session,
                kind,
                record_id,
                action,
                actor_id=actor_id,
                actor_capabilities=actor_capabilities,
                comment=comment,
            )
        factory = get_session_factory()
        async with factory() as own:
            out = await ProgressionService._act_in(
                own,
                kind,
                record_id,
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
        kind: str,
        record_id: str,
        action: str,
        *,
        actor_id: str | None,
        actor_capabilities: list[str] | None,
        comment: str | None,
    ) -> dict[str, Any]:
        record = await ProgressionService._record_in(session, kind, record_id)
        if not record.workflow_instance_id:
            raise ProgressionStateError("The record has no workflow instance")

        result = await WorkflowEngine.act(
            instance_id=record.workflow_instance_id,
            action=action,
            actor_id=actor_id,
            actor_capabilities=actor_capabilities,
            comment=comment,
            session=session,
        )
        record.status = result["state"]
        await session.flush()

        # The change is applied by a subscriber, never here. Publishing the
        # event is all this function does when the flow reaches its applied
        # state - so a bulk year-end run and the office screen take exactly
        # the same path.
        if kind == "promotion" and result["state"] == "promoted":
            await Outbox.publish_and_dispatch(
                session,
                event_type="student.promoted",
                aggregate_type="student_promotion",
                aggregate_id=record.id,
                payload={
                    "promotion_id": record.id,
                    "student_id": record.student_id,
                    "from_section_id": record.from_section_id,
                    "to_section_id": record.to_section_id,
                    "to_programme_id": record.to_programme_id,
                    "new_roll_number": record.new_roll_number,
                },
                dedupe_key=f"student.promoted:{record.id}",
            )
        elif kind == "transfer" and result["state"] == "transferred":
            await Outbox.publish_and_dispatch(
                session,
                event_type="student.transferred",
                aggregate_type="student_transfer",
                aggregate_id=record.id,
                payload={
                    "transfer_id": record.id,
                    "student_id": record.student_id,
                    "kind": record.kind,
                    "from_section_id": record.from_section_id,
                    "to_section_id": record.to_section_id,
                    "to_programme_id": record.to_programme_id,
                },
                dedupe_key=f"student.transferred:{record.id}",
            )

        out = {
            "id": record.id,
            "kind": kind,
            "status": record.status,
            "action": action,
            "from_state": result["from_state"],
            "to_state": result["to_state"],
        }
        return out

    @staticmethod
    async def _record_in(session: AsyncSession, kind: str, record_id: str):
        model = StudentPromotion if kind == "promotion" else StudentTransfer
        record = (
            await session.execute(
                scope_select(select(model).where(model.id == record_id), model)
            )
        ).scalar_one_or_none()
        if record is None:
            raise ProgressionNotFoundError(f"No {kind} {record_id!r}")
        return record

    # ------------------------------------------------------------------
    # applying the change - the subscriber's job, exposed for tests
    # ------------------------------------------------------------------
    @staticmethod
    async def apply_promotion(
        promotion_id: str,
        *,
        actor_id: str | None = None,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        """Move the student. Called by the event subscriber, not by the office."""
        if session is not None:
            return await ProgressionService._apply_promotion_in(
                session, promotion_id, actor_id
            )
        factory = get_session_factory()
        async with factory() as own:
            out = await ProgressionService._apply_promotion_in(
                own, promotion_id, actor_id
            )
            await own.commit()
            return out

    @staticmethod
    async def _apply_promotion_in(
        session: AsyncSession, promotion_id: str, actor_id: str | None
    ) -> dict[str, Any]:
        from app.models.enrollment import Enrollment
        from app.models.student_profile import StudentProfile

        promotion = (
            await session.execute(
                scope_select(
                    select(StudentPromotion).where(StudentPromotion.id == promotion_id),
                    StudentPromotion,
                )
            )
        ).scalar_one_or_none()
        if promotion is None:
            raise ProgressionNotFoundError(f"No promotion {promotion_id!r}")
        # The idempotency guard keys on when the move was applied, not on the
        # status: the status mirrors the workflow, which reaches "promoted"
        # before this subscriber runs.
        if promotion.applied_at is not None:
            return {"id": promotion.id, "status": promotion.status, "already_applied": True}

        profile = (
            await session.execute(
                scope_select(
                    select(StudentProfile).where(
                        StudentProfile.user_id == promotion.student_id
                    ),
                    StudentProfile,
                )
            )
        ).scalar_one_or_none()
        if profile is None:
            raise ProgressionNotFoundError(f"No student {promotion.student_id!r}")

        # Close the old enrolments, open the new ones.
        current = list(
            (
                await session.execute(
                    scope_select(
                        select(Enrollment).where(
                            Enrollment.student_id == promotion.student_id,
                            Enrollment.status == "active",
                        ),
                        Enrollment,
                    )
                )
            ).scalars().all()
        )
        for enrolment in current:
            enrolment.status = "completed"
            enrolment.dropped_at = datetime.now(UTC)

        if promotion.to_section_id:
            new_enrolment = Enrollment(
                student_id=promotion.student_id,
                course_code=promotion.to_programme_id or profile.program_id or "",
                section_id=promotion.to_section_id,
                academic_year=promotion.to_academic_year or "",
                semester="1",
                status="active",
            )
            stamp_instance(new_enrolment)
            session.add(new_enrolment)

        if promotion.to_section_id:
            profile.section_id = promotion.to_section_id
            from app.models.department import Section

            new_level = await session.scalar(
                scope_select(
                    select(Section.class_level).where(Section.id == promotion.to_section_id),
                    Section,
                )
            )
            if new_level:
                profile.class_level = new_level
        if promotion.to_programme_id:
            profile.program_id = promotion.to_programme_id
        if promotion.new_roll_number:
            profile.roll_number = promotion.new_roll_number.upper()
        if promotion.to_academic_year:
            try:
                profile.enrollment_year = int(str(promotion.to_academic_year)[:4])
            except ValueError:
                pass

        promotion.status = "promoted"
        promotion.applied_at = datetime.now(UTC)
        promotion.applied_by = actor_id
        await session.flush()

        logger.info(
            "student %s promoted to section %s",
            promotion.student_id,
            promotion.to_section_id,
        )
        return {
            "id": promotion.id,
            "status": "promoted",
            "student_id": promotion.student_id,
            "to_section_id": promotion.to_section_id,
            "enrolments_closed": len(current),
        }

    @staticmethod
    async def apply_transfer(
        transfer_id: str,
        *,
        actor_id: str | None = None,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        """Move the student sideways."""
        if session is not None:
            return await ProgressionService._apply_transfer_in(
                session, transfer_id, actor_id
            )
        factory = get_session_factory()
        async with factory() as own:
            out = await ProgressionService._apply_transfer_in(own, transfer_id, actor_id)
            await own.commit()
            return out

    @staticmethod
    async def _apply_transfer_in(
        session: AsyncSession, transfer_id: str, actor_id: str | None
    ) -> dict[str, Any]:
        from app.models.enrollment import Enrollment
        from app.models.student_profile import StudentProfile

        transfer = (
            await session.execute(
                scope_select(
                    select(StudentTransfer).where(StudentTransfer.id == transfer_id),
                    StudentTransfer,
                )
            )
        ).scalar_one_or_none()
        if transfer is None:
            raise ProgressionNotFoundError(f"No transfer {transfer_id!r}")
        if transfer.applied_at is not None:
            return {"id": transfer.id, "status": transfer.status, "already_applied": True}

        profile = (
            await session.execute(
                scope_select(
                    select(StudentProfile).where(
                        StudentProfile.user_id == transfer.student_id
                    ),
                    StudentProfile,
                )
            )
        ).scalar_one_or_none()
        if profile is None:
            raise ProgressionNotFoundError(f"No student {transfer.student_id!r}")

        current = list(
            (
                await session.execute(
                    scope_select(
                        select(Enrollment).where(
                            Enrollment.student_id == transfer.student_id,
                            Enrollment.status == "active",
                        ),
                        Enrollment,
                    )
                )
            ).scalars().all()
        )
        for enrolment in current:
            enrolment.status = "transferred"
            enrolment.dropped_at = datetime.now(UTC)

        if transfer.to_section_id:
            new_enrolment = Enrollment(
                student_id=transfer.student_id,
                course_code=transfer.to_programme_id or profile.program_id or "",
                section_id=transfer.to_section_id,
                academic_year=transfer.from_section_id and "",
                semester="1",
                status="active",
            )
            stamp_instance(new_enrolment)
            session.add(new_enrolment)
            profile.section_id = transfer.to_section_id
            from app.models.department import Section

            new_level = await session.scalar(
                scope_select(
                    select(Section.class_level).where(Section.id == transfer.to_section_id),
                    Section,
                )
            )
            if new_level:
                profile.class_level = new_level

        if transfer.to_programme_id:
            profile.program_id = transfer.to_programme_id

        transfer.status = "transferred"
        transfer.applied_at = datetime.now(UTC)
        transfer.applied_by = actor_id
        await session.flush()

        logger.info(
            "student %s transferred to section %s",
            transfer.student_id,
            transfer.to_section_id,
        )
        return {
            "id": transfer.id,
            "status": "transferred",
            "student_id": transfer.student_id,
            "to_section_id": transfer.to_section_id,
            "enrolments_closed": len(current),
        }

    # ------------------------------------------------------------------
    # alumni
    # ------------------------------------------------------------------
    @staticmethod
    async def record_alumnus(
        *,
        student_id: str,
        exit_request_id: str | None = None,
        left_on: date | None = None,
        destination: str | None = None,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        """Write the alumni record for a student who has left."""
        if session is not None:
            return await ProgressionService._record_alumnus_in(
                session,
                student_id=student_id,
                exit_request_id=exit_request_id,
                left_on=left_on,
                destination=destination,
            )
        factory = get_session_factory()
        async with factory() as own:
            out = await ProgressionService._record_alumnus_in(
                own,
                student_id=student_id,
                exit_request_id=exit_request_id,
                left_on=left_on,
                destination=destination,
            )
            await own.commit()
            return out

    @staticmethod
    async def _record_alumnus_in(
        session: AsyncSession,
        *,
        student_id: str,
        exit_request_id: str | None,
        left_on: date | None,
        destination: str | None,
    ) -> dict[str, Any]:
        from app.models.student_profile import StudentProfile
        from app.models.user import User

        profile = (
            await session.execute(
                scope_select(
                    select(StudentProfile).where(StudentProfile.user_id == student_id),
                    StudentProfile,
                )
            )
        ).scalar_one_or_none()
        if profile is None:
            raise ProgressionNotFoundError(f"No student {student_id!r}")

        user = (
            await session.execute(
                scope_select(select(User).where(User.id == student_id), User)
            )
        ).scalar_one_or_none()

        existing = (
            await session.execute(
                scope_select(
                    select(AlumniRecord).where(
                        AlumniRecord.student_id == student_id
                    ),
                    AlumniRecord,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            return {"id": existing.id, "student_id": student_id, "already_recorded": True}

        record = AlumniRecord(
            student_id=student_id,
            full_name=(user.name if user else "") or student_id,
            roll_number=profile.roll_number,
            programme_id=profile.program_id,
            section_id=profile.section_id,
            academic_year=profile.enrollment_year and f"{profile.enrollment_year}",
            batch_year=profile.enrollment_year,
            left_on=left_on,
            destination=destination,
            email=(user.email if user else None),
            phone=(user.phone if user else None),
            exit_request_id=exit_request_id,
            is_contactable=True,
        )
        stamp_instance(record)
        session.add(record)
        await session.flush()

        logger.info("alumnus recorded for %s", student_id)
        return {
            "id": record.id,
            "student_id": student_id,
            "full_name": record.full_name,
            "left_on": left_on.isoformat() if left_on else None,
        }

    # ------------------------------------------------------------------
    # bulk promotion - a whole section at year end
    # ------------------------------------------------------------------
    @staticmethod
    async def bulk_promote_section(
        *,
        from_section_id: str,
        to_section_id: str,
        to_academic_year: str | None = None,
        to_programme_id: str | None = None,
        reason: str | None = None,
        requested_by: str | None = None,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        """Propose a promotion for every student in a section.

        Each student gets their own promotion, so each one is approved and
        applied on its own - the bulk run is a convenience, not a shortcut
        around the workflow. The office can still stop one student by
        rejecting their promotion.
        """
        if session is not None:
            return await ProgressionService._bulk_promote_section_in(
                session,
                from_section_id=from_section_id,
                to_section_id=to_section_id,
                to_academic_year=to_academic_year,
                to_programme_id=to_programme_id,
                reason=reason,
                requested_by=requested_by,
            )
        factory = get_session_factory()
        async with factory() as own:
            out = await ProgressionService._bulk_promote_section_in(
                own,
                from_section_id=from_section_id,
                to_section_id=to_section_id,
                to_academic_year=to_academic_year,
                to_programme_id=to_programme_id,
                reason=reason,
                requested_by=requested_by,
            )
            await own.commit()
            return out

    @staticmethod
    async def _bulk_promote_section_in(
        session: AsyncSession,
        *,
        from_section_id: str,
        to_section_id: str,
        to_academic_year: str | None,
        to_programme_id: str | None,
        reason: str | None,
        requested_by: str | None,
    ) -> dict[str, Any]:
        from app.models.enrollment import Enrollment
        from app.models.student_profile import StudentProfile

        students = list(
            (
                await session.execute(
                    scope_select(
                        select(StudentProfile.user_id)
                        .join(
                            Enrollment,
                            Enrollment.student_id == StudentProfile.user_id,
                        )
                        .where(
                            Enrollment.section_id == from_section_id,
                            Enrollment.status == "active",
                        ),
                        StudentProfile,
                    )
                )
            )
            .scalars().all()
        )
        if not students:
            raise ProgressionError(
                f"No active students in section {from_section_id!r}"
            )

        proposed: list[dict[str, Any]] = []
        skipped: list[dict[str, str]] = []
        for student_id in students:
            try:
                promotion = await ProgressionService._request_promotion_in(
                    session,
                    student_id=student_id,
                    to_section_id=to_section_id,
                    to_programme_id=to_programme_id,
                    to_academic_year=to_academic_year,
                    new_roll_number=None,
                    reason=reason,
                    requested_by=requested_by,
                )
                proposed.append(promotion)
            except ProgressionStateError as exc:
                # One student already has an open promotion. That is not a
                # reason to fail the whole run.
                skipped.append({"student_id": student_id, "reason": str(exc)})

        logger.info(
            "bulk promotion %s -> %s: %s proposed, %s skipped",
            from_section_id,
            to_section_id,
            len(proposed),
            len(skipped),
        )
        return {
            "from_section_id": from_section_id,
            "to_section_id": to_section_id,
            "students": len(students),
            "proposed": proposed,
            "skipped": skipped,
        }

    # ------------------------------------------------------------------
    # reads
    # ------------------------------------------------------------------
    @staticmethod
    async def get(
        session: AsyncSession, kind: str, record_id: str
    ) -> dict[str, Any] | None:
        record = await ProgressionService._record_in(session, kind, record_id)
        data = {
            "id": record.id,
            "student_id": record.student_id,
            "status": record.status,
            "reason": record.reason,
            "requested_at": record.requested_at.isoformat()
            if record.requested_at
            else None,
            "applied_at": record.applied_at.isoformat() if record.applied_at else None,
        }
        if kind == "promotion":
            data.update(
                {
                    "from_section_id": record.from_section_id,
                    "to_section_id": record.to_section_id,
                    "to_academic_year": record.to_academic_year,
                    "new_roll_number": record.new_roll_number,
                }
            )
        else:
            data.update(
                {
                    "kind": record.kind,
                    "from_section_id": record.from_section_id,
                    "to_section_id": record.to_section_id,
                    "effective_from": record.effective_from.isoformat()
                    if record.effective_from
                    else None,
                }
            )
        return data

    @staticmethod
    async def list_alumni(
        session: AsyncSession, *, limit: int = 100, search: str | None = None,
        section_ids: set[str] | None = None,
    ) -> list[dict[str, Any]]:
        stmt = scope_select(select(AlumniRecord), AlumniRecord)
        if section_ids:
            stmt = stmt.where(AlumniRecord.section_id.in_(section_ids))
        if search:
            like = f"%{search.strip()}%"
            stmt = stmt.where(
                AlumniRecord.full_name.ilike(like) | AlumniRecord.roll_number.ilike(like)
            )
        rows = (
            await session.execute(
                stmt.order_by(AlumniRecord.left_on.desc().nullslast())
                .order_by(AlumniRecord.created_at.desc())
                .limit(limit)
            )
        ).scalars().all()
        return [
            {
                "id": r.id,
                "student_id": r.student_id,
                "full_name": r.full_name,
                "roll_number": r.roll_number,
                "programme_id": r.programme_id,
                "batch_year": r.batch_year,
                "left_on": r.left_on.isoformat() if r.left_on else None,
                "destination": r.destination,
            }
            for r in rows
        ]


__all__ = [
    "PROMOTION_WORKFLOW",
    "ProgressionError",
    "ProgressionNotFoundError",
    "ProgressionService",
    "ProgressionStateError",
    "TRANSFER_WORKFLOW",
]
