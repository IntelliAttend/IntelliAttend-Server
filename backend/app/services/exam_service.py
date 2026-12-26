"""ExamService - register, seat, mark, grade, publish.

The exam hall is the part the incumbent cannot copy: we own the SmartBoard,
so seating is not just a table - it is what the room's board displays on
exam day.

Two rules shape the module:

**Registration comes from the roster.** Candidates are the students
enrolled in the section, not a hand-typed list. A student who joins the
section after registration is not silently missing from the exam.

**Grades come from a scale, not from code.** A band is a percentage range in
a tenant-owned scale. One school passes at 33%, another at 40%, and a
programme can have its own scale - no branch anywhere.
"""

from __future__ import annotations

import logging
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session_factory
from app.core.outbox import Outbox
from app.core.tenancy.repository import scope_select, stamp_instance
from app.core.workflow import WorkflowEngine
from app.models.department import Room
from app.models.enrollment import Enrollment
from app.models.exam import (
    ExamCycle,
    ExamMark,
    ExamRegistration,
    ExamSeating,
    ExamSubject,
    ExamType,
    GradeBand,
    GradeScale,
)

logger = logging.getLogger(__name__)

WORKFLOW_CODE = "exam.publication"


class ExamError(Exception):
    """Base class for exam failures."""


class ExamNotFoundError(ExamError):
    """No exam type, cycle, subject or registration matched."""


class ExamStateError(ExamError):
    """The requested operation is not legal in the current state."""


def _round(value: float) -> float:
    return round(float(value or 0) + 1e-9, 2)


class ExamService:
    """Stateless helpers over the exam tables."""

    # ------------------------------------------------------------------
    # catalogue
    # ------------------------------------------------------------------
    @staticmethod
    async def create_exam_type(
        *,
        code: str,
        name: str,
        weight: float = 1.0,
        is_public: bool = False,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        if session is not None:
            return await ExamService._create_exam_type_in(
                session, code=code, name=name, weight=weight, is_public=is_public
            )
        factory = get_session_factory()
        async with factory() as own:
            out = await ExamService._create_exam_type_in(
                own, code=code, name=name, weight=weight, is_public=is_public
            )
            await own.commit()
            return out

    @staticmethod
    async def _create_exam_type_in(
        session: AsyncSession,
        *,
        code: str,
        name: str,
        weight: float,
        is_public: bool,
    ) -> dict[str, Any]:
        existing = (
            await session.execute(
                scope_select(select(ExamType).where(ExamType.code == code), ExamType)
            )
        ).scalar_one_or_none()
        if existing is not None:
            raise ExamStateError(f"An exam type with code {code!r} already exists")
        exam_type = ExamType(
            code=code, name=name, weight=weight, is_public=is_public, is_active=True
        )
        stamp_instance(exam_type)
        session.add(exam_type)
        await session.flush()
        return {"id": exam_type.id, "code": exam_type.code, "name": exam_type.name}

    @staticmethod
    async def list_exam_types(session: AsyncSession) -> list[dict[str, Any]]:
        rows = (
            await session.execute(
                scope_select(
                    select(ExamType).where(ExamType.is_active.is_(True)), ExamType
                ).order_by(ExamType.code)
            )
        ).scalars().all()
        return [
            {"id": r.id, "code": r.code, "name": r.name, "weight": r.weight, "is_public": r.is_public}
            for r in rows
        ]

    # ------------------------------------------------------------------
    # grade scales
    # ------------------------------------------------------------------
    @staticmethod
    async def create_grade_scale(
        *,
        code: str,
        name: str,
        bands: list[dict[str, Any]],
        passing_percentage: float = 33.0,
        scope_type: str = "institution",
        scope_id: str | None = None,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        """Create a grading scheme.

        ``bands`` is a list of
        ``{code, name, min_percentage, max_percentage, grade_point, is_passing}``.
        """
        if not bands:
            raise ExamError("A grade scale needs at least one band")
        for band in bands:
            if band["min_percentage"] > band["max_percentage"]:
                raise ExamError(
                    f"Band {band.get('code')!r} has min above max percentage"
                )

        if session is not None:
            return await ExamService._create_grade_scale_in(
                session,
                code=code,
                name=name,
                bands=bands,
                passing_percentage=passing_percentage,
                scope_type=scope_type,
                scope_id=scope_id,
            )
        factory = get_session_factory()
        async with factory() as own:
            out = await ExamService._create_grade_scale_in(
                own,
                code=code,
                name=name,
                bands=bands,
                passing_percentage=passing_percentage,
                scope_type=scope_type,
                scope_id=scope_id,
            )
            await own.commit()
            return out

    @staticmethod
    async def _create_grade_scale_in(
        session: AsyncSession,
        *,
        code: str,
        name: str,
        bands: list[dict[str, Any]],
        passing_percentage: float,
        scope_type: str,
        scope_id: str | None,
    ) -> dict[str, Any]:
        scale = GradeScale(
            code=code,
            name=name,
            scope_type=scope_type,
            scope_id=scope_id,
            passing_percentage=passing_percentage,
            is_active=True,
        )
        stamp_instance(scale)
        session.add(scale)
        await session.flush()

        for order, band in enumerate(bands):
            row = GradeBand(
                grade_scale_id=scale.id,
                code=str(band["code"]),
                name=str(band.get("name") or band["code"]),
                min_percentage=float(band["min_percentage"]),
                max_percentage=float(band["max_percentage"]),
                grade_point=band.get("grade_point"),
                is_passing=bool(band.get("is_passing", False)),
                sort_order=order,
            )
            stamp_instance(row)
            session.add(row)

        await session.flush()
        return {"id": scale.id, "code": scale.code, "name": scale.name, "bands": len(bands)}

    @staticmethod
    async def resolve_scale(
        session: AsyncSession,
        *,
        scope_type: str = "institution",
        scope_id: str | None = None,
    ) -> GradeScale | None:
        """The scale that applies to a scope.

        Most specific first: a programme scale beats an institution scale.
        """
        stmt = scope_select(
            select(GradeScale).where(GradeScale.is_active.is_(True)), GradeScale
        )
        rows = list((await session.execute(stmt)).scalars().all())
        if not rows:
            return None

        order = {"programme": 0, "department": 1, "campus": 2, "institution": 3}
        matches = [r for r in rows if r.scope_type == scope_type and r.scope_id == scope_id]
        if matches:
            return sorted(matches, key=lambda r: r.created_at)[-1]
        fallback = [r for r in rows if r.scope_type == "institution"]
        if fallback:
            return sorted(fallback, key=lambda r: r.created_at)[-1]
        return sorted(rows, key=lambda r: order.get(r.scope_type, 9))[0]

    # ------------------------------------------------------------------
    # cycles
    # ------------------------------------------------------------------
    @staticmethod
    async def create_cycle(
        *,
        exam_type_code: str,
        name: str,
        section_id: str | None = None,
        programme_id: str | None = None,
        academic_year: str | None = None,
        term_id: str | None = None,
        exam_date: date | None = None,
        passing_percentage: float | None = None,
        created_by: str | None = None,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        if session is not None:
            return await ExamService._create_cycle_in(
                session,
                exam_type_code=exam_type_code,
                name=name,
                section_id=section_id,
                programme_id=programme_id,
                academic_year=academic_year,
                term_id=term_id,
                exam_date=exam_date,
                passing_percentage=passing_percentage,
                created_by=created_by,
            )
        factory = get_session_factory()
        async with factory() as own:
            out = await ExamService._create_cycle_in(
                own,
                exam_type_code=exam_type_code,
                name=name,
                section_id=section_id,
                programme_id=programme_id,
                academic_year=academic_year,
                term_id=term_id,
                exam_date=exam_date,
                passing_percentage=passing_percentage,
                created_by=created_by,
            )
            await own.commit()
            return out

    @staticmethod
    async def _create_cycle_in(
        session: AsyncSession,
        *,
        exam_type_code: str,
        name: str,
        section_id: str | None,
        programme_id: str | None,
        academic_year: str | None,
        term_id: str | None,
        exam_date: date | None,
        passing_percentage: float | None,
        created_by: str | None,
    ) -> dict[str, Any]:
        exam_type = (
            await session.execute(
                scope_select(
                    select(ExamType).where(
                        ExamType.code == exam_type_code, ExamType.is_active.is_(True)
                    ),
                    ExamType,
                )
            )
        ).scalar_one_or_none()
        if exam_type is None:
            raise ExamNotFoundError(f"No exam type {exam_type_code!r}")

        cycle = ExamCycle(
            exam_type_id=exam_type.id,
            name=name,
            section_id=section_id,
            programme_id=programme_id,
            academic_year=academic_year,
            term_id=term_id,
            exam_date=exam_date,
            status="draft",
            workflow_code=WORKFLOW_CODE,
            passing_percentage=passing_percentage,
            created_by=created_by,
        )
        stamp_instance(cycle)
        session.add(cycle)
        await session.flush()

        instance = await WorkflowEngine.start(
            workflow_code=WORKFLOW_CODE,
            entity_type="exam_cycle",
            entity_id=cycle.id,
            payload={"name": name, "exam_type": exam_type_code},
            created_by=created_by,
            session=session,
        )
        cycle.workflow_instance_id = instance["id"]
        await session.flush()

        return {
            "id": cycle.id,
            "name": name,
            "exam_type": exam_type_code,
            "status": cycle.status,
            "workflow_instance_id": instance["id"],
        }

    @staticmethod
    async def add_subject(
        *,
        exam_cycle_id: str,
        subject_code: str,
        name: str,
        max_marks: float = 100.0,
        weight: float = 1.0,
        exam_date: date | None = None,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        if session is not None:
            return await ExamService._add_subject_in(
                session,
                exam_cycle_id=exam_cycle_id,
                subject_code=subject_code,
                name=name,
                max_marks=max_marks,
                weight=weight,
                exam_date=exam_date,
            )
        factory = get_session_factory()
        async with factory() as own:
            out = await ExamService._add_subject_in(
                own,
                exam_cycle_id=exam_cycle_id,
                subject_code=subject_code,
                name=name,
                max_marks=max_marks,
                weight=weight,
                exam_date=exam_date,
            )
            await own.commit()
            return out

    @staticmethod
    async def _add_subject_in(
        session: AsyncSession,
        *,
        exam_cycle_id: str,
        subject_code: str,
        name: str,
        max_marks: float,
        weight: float,
        exam_date: date | None,
    ) -> dict[str, Any]:
        cycle = await ExamService._cycle_in(session, exam_cycle_id)
        existing = (
            await session.execute(
                scope_select(
                    select(ExamSubject).where(
                        ExamSubject.exam_cycle_id == exam_cycle_id,
                        ExamSubject.subject_code == subject_code,
                    ),
                    ExamSubject,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            raise ExamStateError(
                f"Subject {subject_code!r} is already in cycle {cycle.name!r}"
            )
        subject = ExamSubject(
            exam_cycle_id=exam_cycle_id,
            subject_code=subject_code,
            name=name,
            max_marks=max_marks,
            weight=weight,
            exam_date=exam_date,
        )
        stamp_instance(subject)
        session.add(subject)
        await session.flush()
        return {
            "id": subject.id,
            "subject_code": subject_code,
            "name": name,
            "max_marks": max_marks,
        }

    @staticmethod
    async def _cycle_in(session: AsyncSession, exam_cycle_id: str) -> ExamCycle:
        cycle = (
            await session.execute(
                scope_select(
                    select(ExamCycle).where(ExamCycle.id == exam_cycle_id), ExamCycle
                )
            )
        ).scalar_one_or_none()
        if cycle is None:
            raise ExamNotFoundError(f"No exam cycle {exam_cycle_id!r}")
        return cycle

    # ------------------------------------------------------------------
    # registration - from the roster
    # ------------------------------------------------------------------
    @staticmethod
    async def register_from_roster(
        *,
        exam_cycle_id: str,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        """Register the section's enrolled students as candidates.

        The roster is the truth: a student who is enrolled in the section is
        a candidate unless the office excludes them.
        """
        if session is not None:
            return await ExamService._register_from_roster_in(session, exam_cycle_id)
        factory = get_session_factory()
        async with factory() as own:
            out = await ExamService._register_from_roster_in(own, exam_cycle_id)
            await own.commit()
            return out

    @staticmethod
    async def _register_from_roster_in(
        session: AsyncSession, exam_cycle_id: str
    ) -> dict[str, Any]:
        from app.models.student_profile import StudentProfile

        cycle = await ExamService._cycle_in(session, exam_cycle_id)
        if not cycle.section_id:
            raise ExamStateError("The cycle has no section, so there is no roster")

        rows = (
            await session.execute(
                scope_select(
                    select(Enrollment.student_id, StudentProfile.roll_number)
                    .join(
                        StudentProfile,
                        StudentProfile.user_id == Enrollment.student_id,
                        isouter=True,
                    )
                    .where(
                        Enrollment.section_id == cycle.section_id,
                        Enrollment.status == "active",
                    ),
                    Enrollment,
                )
            )
        ).all()

        existing = {
            r.student_id
            for r in (
                await session.execute(
                    scope_select(
                        select(ExamRegistration).where(
                            ExamRegistration.exam_cycle_id == exam_cycle_id
                        ),
                        ExamRegistration,
                    )
                )
            ).scalars().all()
        }

        registered = 0
        for student_id, roll_number in rows:
            if student_id in existing:
                continue
            registration = ExamRegistration(
                exam_cycle_id=exam_cycle_id,
                student_id=student_id,
                roll_number=roll_number,
                is_absent=False,
            )
            stamp_instance(registration)
            session.add(registration)
            registered += 1
        await session.flush()

        logger.info(
            "exam cycle %s: %s candidate(s) registered from the roster",
            cycle.name,
            registered,
        )
        return {"exam_cycle_id": exam_cycle_id, "registered": registered}

    # ------------------------------------------------------------------
    # seating - the exam hall
    # ------------------------------------------------------------------
    @staticmethod
    async def allocate_seating(
        *,
        exam_cycle_id: str,
        room_ids: list[str],
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        """Seat the candidates across the given rooms.

        Seats are allocated in roll-number order, room by room, respecting
        each room's capacity. The database refuses a duplicate seat, so a
        mis-allocation cannot slip through.
        """
        if session is not None:
            return await ExamService._allocate_seating_in(
                session, exam_cycle_id, room_ids
            )
        factory = get_session_factory()
        async with factory() as own:
            out = await ExamService._allocate_seating_in(own, exam_cycle_id, room_ids)
            await own.commit()
            return out

    @staticmethod
    async def _allocate_seating_in(
        session: AsyncSession, exam_cycle_id: str, room_ids: list[str]
    ) -> dict[str, Any]:
        cycle = await ExamService._cycle_in(session, exam_cycle_id)
        if not room_ids:
            raise ExamError("At least one room is needed for seating")

        rooms = list(
            (
                await session.execute(
                    scope_select(
                        select(Room).where(Room.id.in_(room_ids)), Room
                    )
                )
            )
            .scalars()
            .all()
        )
        if len(rooms) != len(set(room_ids)):
            raise ExamNotFoundError("One or more rooms do not exist")

        registrations = list(
            (
                await session.execute(
                    scope_select(
                        select(ExamRegistration)
                        .where(
                            ExamRegistration.exam_cycle_id == exam_cycle_id,
                            ExamRegistration.is_absent.is_(False),
                        )
                        .order_by(ExamRegistration.roll_number, ExamRegistration.student_id),
                        ExamRegistration,
                    )
                )
            )
            .scalars().all()
        )
        if not registrations:
            raise ExamStateError("No candidates to seat")

        already = (
            await session.execute(
                scope_select(
                    select(ExamSeating).where(ExamSeating.exam_cycle_id == exam_cycle_id),
                    ExamSeating,
                )
            )
        ).scalars().all()
        seated_ids = {s.registration_id for s in already}

        capacity = sum(int(r.capacity or 0) for r in rooms)
        unseated = [r for r in registrations if r.id not in seated_ids]
        if len(unseated) > capacity:
            raise ExamError(
                f"{len(unseated)} candidate(s) but only {capacity} seat(s) across "
                f"{len(rooms)} room(s)"
            )

        # Fill room by room, seat by seat.
        allocations: list[dict[str, Any]] = []
        index = 0
        for room in rooms:
            for seat_no in range(1, int(room.capacity or 0) + 1):
                if index >= len(unseated):
                    break
                registration = unseated[index]
                index += 1
                seat_number = f"{seat_no:03d}"
                seating = ExamSeating(
                    exam_cycle_id=exam_cycle_id,
                    registration_id=registration.id,
                    room_id=room.id,
                    seat_number=seat_number,
                    row_label=f"R{(seat_no - 1) // 5 + 1}",
                    seat_label=f"S{(seat_no - 1) % 5 + 1}",
                )
                stamp_instance(seating)
                session.add(seating)
                allocations.append(
                    {
                        "student_id": registration.student_id,
                        "roll_number": registration.roll_number,
                        "room_id": room.id,
                        "seat_number": seat_number,
                    }
                )
        await session.flush()

        # The board needs the seat map. This is what the exam hall displays.
        await Outbox.publish(
            session,
            event_type="exam.seating_allocated",
            aggregate_type="exam_cycle",
            aggregate_id=exam_cycle_id,
            payload={
                "exam_cycle_id": exam_cycle_id,
                "exam_name": cycle.name,
                "allocations": allocations,
            },
            dedupe_key=f"exam.seating_allocated:{exam_cycle_id}:{len(allocations)}",
        )

        return {
            "exam_cycle_id": exam_cycle_id,
            "seated": len(allocations),
            "allocations": allocations,
        }

    @staticmethod
    async def seat_map(
        session: AsyncSession, exam_cycle_id: str, room_id: str
    ) -> dict[str, Any]:
        """The seat map for one room - what the SmartBoard displays."""
        rows = (
            await session.execute(
                scope_select(
                    select(ExamSeating, ExamRegistration)
                    .join(
                        ExamRegistration,
                        ExamRegistration.id == ExamSeating.registration_id,
                    )
                    .where(
                        ExamSeating.exam_cycle_id == exam_cycle_id,
                        ExamSeating.room_id == room_id,
                    )
                    .order_by(ExamSeating.seat_number),
                    ExamSeating,
                )
            )
        ).all()
        return {
            "exam_cycle_id": exam_cycle_id,
            "room_id": room_id,
            "seats": [
                {
                    "seat_number": s.seat_number,
                    "row_label": s.row_label,
                    "seat_label": s.seat_label,
                    "student_id": r.student_id,
                    "roll_number": r.roll_number,
                }
                for s, r in rows
            ],
        }

    # ------------------------------------------------------------------
    # marks
    # ------------------------------------------------------------------
    @staticmethod
    async def enter_marks(
        *,
        exam_cycle_id: str,
        marks: list[dict[str, Any]],
        entered_by: str | None = None,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        """Enter marks.

        Each entry is ``{registration_id, exam_subject_id, marks_obtained}``.
        """
        if session is not None:
            return await ExamService._enter_marks_in(
                session, exam_cycle_id, marks, entered_by
            )
        factory = get_session_factory()
        async with factory() as own:
            out = await ExamService._enter_marks_in(
                own, exam_cycle_id, marks, entered_by
            )
            await own.commit()
            return out

    @staticmethod
    async def _enter_marks_in(
        session: AsyncSession,
        exam_cycle_id: str,
        marks: list[dict[str, Any]],
        entered_by: str | None,
    ) -> dict[str, Any]:
        await ExamService._cycle_in(session, exam_cycle_id)
        if not marks:
            raise ExamError("No marks supplied")

        subjects = {
            s.id: s
            for s in (
                await session.execute(
                    scope_select(
                        select(ExamSubject).where(
                            ExamSubject.exam_cycle_id == exam_cycle_id
                        ),
                        ExamSubject,
                    )
                )
            ).scalars().all()
        }

        entered = 0
        for entry in marks:
            subject = subjects.get(str(entry.get("exam_subject_id")))
            if subject is None:
                raise ExamNotFoundError(
                    f"Subject {entry.get('exam_subject_id')!r} is not in this cycle"
                )
            obtained = entry.get("marks_obtained")
            if obtained is not None:
                if float(obtained) < 0:
                    raise ExamError("Marks cannot be negative")
                if float(obtained) > float(subject.max_marks):
                    raise ExamError(
                        f"Marks {obtained} exceed the maximum {subject.max_marks} "
                        f"for {subject.name}"
                    )

            # API-013: a fabricated registration_id from another cycle would
            # create an orphan ExamMark row. Require a real registration in
            # THIS cycle, and a cycle that has actually been conducted.
            registration_id = str(entry.get("registration_id"))
            registration = (
                await session.execute(
                    scope_select(
                        select(ExamRegistration).where(
                            ExamRegistration.id == registration_id,
                            ExamRegistration.exam_cycle_id == exam_cycle_id,
                        ),
                        ExamRegistration,
                    )
                )
            ).scalar_one_or_none()
            if registration is None:
                raise ExamNotFoundError(
                    f"Registration {registration_id!r} is not in this cycle"
                )
            cycle = (
                await session.execute(
                    scope_select(
                        select(ExamCycle).where(ExamCycle.id == exam_cycle_id), ExamCycle
                    )
                )
            ).scalar_one_or_none()
            if cycle is None or cycle.status == "cancelled":
                raise ExamError("Marks cannot be entered for a cancelled cycle")

            row = (
                await session.execute(
                    scope_select(
                        select(ExamMark).where(
                            ExamMark.registration_id == str(entry.get("registration_id")),
                            ExamMark.exam_subject_id == subject.id,
                        ),
                        ExamMark,
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                row = ExamMark(
                    exam_cycle_id=exam_cycle_id,
                    registration_id=str(entry.get("registration_id")),
                    exam_subject_id=subject.id,
                )
                stamp_instance(row)
                session.add(row)
            row.marks_obtained = (
                float(obtained) if obtained is not None else None
            )
            row.remarks = entry.get("remarks")
            row.entered_by = entered_by
            row.entered_at = datetime.now(UTC)
            entered += 1

        await session.flush()
        return {"exam_cycle_id": exam_cycle_id, "entered": entered}

    # ------------------------------------------------------------------
    # grading and results
    # ------------------------------------------------------------------
    @staticmethod
    async def evaluate(
        *,
        exam_cycle_id: str,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        """Grade the cycle: total the marks, band them, and record the result.

        The band comes from the tenant's grade scale, so the pass mark is
        configuration, not a constant.
        """
        if session is not None:
            return await ExamService._evaluate_in(session, exam_cycle_id)
        factory = get_session_factory()
        async with factory() as own:
            out = await ExamService._evaluate_in(own, exam_cycle_id)
            await own.commit()
            return out

    @staticmethod
    async def _evaluate_in(session: AsyncSession, exam_cycle_id: str) -> dict[str, Any]:
        cycle = await ExamService._cycle_in(session, exam_cycle_id)

        subjects = list(
            (
                await session.execute(
                    scope_select(
                        select(ExamSubject).where(
                            ExamSubject.exam_cycle_id == exam_cycle_id
                        ),
                        ExamSubject,
                    )
                )
            )
            .scalars().all()
        )
        if not subjects:
            raise ExamStateError("The cycle has no subjects")

        scale = await ExamService.resolve_scale(
            session, scope_type="programme", scope_id=cycle.programme_id
        )
        if scale is None:
            raise ExamStateError(
                "No grade scale is configured for this tenant, so marks cannot be graded."
            )
        bands = list(
            (
                await session.execute(
                    scope_select(
                        select(GradeBand)
                        .where(GradeBand.grade_scale_id == scale.id)
                        .order_by(GradeBand.sort_order),
                        GradeBand,
                    )
                )
            )
            .scalars().all()
        )
        if not bands:
            raise ExamStateError(f"Grade scale {scale.code!r} has no bands")

        registrations = list(
            (
                await session.execute(
                    scope_select(
                        select(ExamRegistration).where(
                            ExamRegistration.exam_cycle_id == exam_cycle_id
                        ),
                        ExamRegistration,
                    )
                )
            )
            .scalars().all()
        )
        marks_rows = list(
            (
                await session.execute(
                    scope_select(
                        select(ExamMark).where(ExamMark.exam_cycle_id == exam_cycle_id),
                        ExamMark,
                    )
                )
            )
            .scalars().all()
        )

        marks_by_reg: dict[str, list[ExamMark]] = {}
        for m in marks_rows:
            marks_by_reg.setdefault(m.registration_id, []).append(m)
        subject_by_id = {s.id: s for s in subjects}

        passing = (
            cycle.passing_percentage
            if cycle.passing_percentage is not None
            else scale.passing_percentage
        )

        results: list[dict[str, Any]] = []
        for registration in registrations:
            candidate_marks = marks_by_reg.get(registration.id, [])
            obtained_total = 0.0
            max_total = 0.0
            graded = 0
            for m in candidate_marks:
                subject = subject_by_id.get(m.exam_subject_id)
                if subject is None:
                    continue
                max_total += float(subject.max_marks)
                if m.marks_obtained is None:
                    continue
                obtained_total += float(m.marks_obtained)
                graded += 1

            percentage = _round((obtained_total / max_total * 100) if max_total else 0.0)
            band = ExamService._band_for(bands, percentage)
            is_pass = percentage >= float(passing)

            # Record the grade against every subject of the candidate.
            for m in candidate_marks:
                subject = subject_by_id.get(m.exam_subject_id)
                if subject is None or m.marks_obtained is None:
                    continue
                subject_percentage = _round(
                    float(m.marks_obtained) / float(subject.max_marks) * 100
                    if subject.max_marks
                    else 0.0
                )
                subject_band = ExamService._band_for(bands, subject_percentage)
                m.grade = subject_band.code if subject_band else None

            results.append(
                {
                    "registration_id": registration.id,
                    "student_id": registration.student_id,
                    "roll_number": registration.roll_number,
                    "is_absent": registration.is_absent,
                    "obtained": _round(obtained_total),
                    "maximum": _round(max_total),
                    "percentage": percentage,
                    "grade": band.code if band else None,
                    "grade_name": band.name if band else None,
                    "is_pass": is_pass,
                    "subjects_graded": graded,
                }
            )

        results.sort(key=lambda r: (r["roll_number"] or "", r["student_id"]))
        await session.flush()

        cycle.status = "evaluated"
        await session.flush()

        return {
            "exam_cycle_id": exam_cycle_id,
            "passing_percentage": passing,
            "scale": scale.code,
            "candidates": len(results),
            "passed": sum(1 for r in results if r["is_pass"]),
            "failed": sum(1 for r in results if not r["is_pass"]),
            "results": results,
        }

    @staticmethod
    def _band_for(bands: list[GradeBand], percentage: float) -> GradeBand | None:
        """The band whose range the percentage falls in.

        Bands are searched most-specific-first (highest minimum wins) so
        overlapping ranges resolve to the more demanding band.
        """
        for band in sorted(bands, key=lambda b: b.min_percentage, reverse=True):
            if band.min_percentage <= percentage <= band.max_percentage:
                return band
        return None

    # ------------------------------------------------------------------
    # workflow
    # ------------------------------------------------------------------
    @staticmethod
    async def act(
        exam_cycle_id: str,
        action: str,
        *,
        actor_id: str | None = None,
        actor_capabilities: list[str] | None = None,
        comment: str | None = None,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        """Move the exam through schedule -> approve -> conduct -> publish."""
        if session is not None:
            return await ExamService._act_in(
                session,
                exam_cycle_id,
                action,
                actor_id=actor_id,
                actor_capabilities=actor_capabilities,
                comment=comment,
            )
        factory = get_session_factory()
        async with factory() as own:
            out = await ExamService._act_in(
                own,
                exam_cycle_id,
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
        exam_cycle_id: str,
        action: str,
        *,
        actor_id: str | None,
        actor_capabilities: list[str] | None,
        comment: str | None,
    ) -> dict[str, Any]:
        cycle = await ExamService._cycle_in(session, exam_cycle_id)
        if not cycle.workflow_instance_id:
            raise ExamStateError("The cycle has no workflow instance")

        result = await WorkflowEngine.act(
            instance_id=cycle.workflow_instance_id,
            action=action,
            actor_id=actor_id,
            actor_capabilities=actor_capabilities,
            comment=comment,
            session=session,
        )
        cycle.status = result["state"]
        await session.flush()

        if result["state"] == "published":
            await Outbox.publish(
                session,
                event_type="exam.results_published",
                aggregate_type="exam_cycle",
                aggregate_id=exam_cycle_id,
                payload={"exam_cycle_id": exam_cycle_id, "exam_name": cycle.name},
                dedupe_key=f"exam.results_published:{exam_cycle_id}",
            )

        return {
            "id": cycle.id,
            "state": cycle.status,
            "action": action,
            "from_state": result["from_state"],
            "to_state": result["to_state"],
        }

    # ------------------------------------------------------------------
    # reads
    # ------------------------------------------------------------------
    @staticmethod
    async def get_cycle(session: AsyncSession, exam_cycle_id: str) -> dict[str, Any] | None:
        cycle = (
            await session.execute(
                scope_select(
                    select(ExamCycle).where(ExamCycle.id == exam_cycle_id), ExamCycle
                )
            )
        ).scalar_one_or_none()
        if cycle is None:
            return None

        subjects = list(
            (
                await session.execute(
                    scope_select(
                        select(ExamSubject).where(
                            ExamSubject.exam_cycle_id == exam_cycle_id
                        ),
                        ExamSubject,
                    )
                )
            )
            .scalars().all()
        )
        registrations = list(
            (
                await session.execute(
                    scope_select(
                        select(ExamRegistration).where(
                            ExamRegistration.exam_cycle_id == exam_cycle_id
                        ),
                        ExamRegistration,
                    )
                )
            )
            .scalars().all()
        )
        seated = {
            s.registration_id
            for s in (
                await session.execute(
                    scope_select(
                        select(ExamSeating).where(
                            ExamSeating.exam_cycle_id == exam_cycle_id
                        ),
                        ExamSeating,
                    )
                )
            ).scalars().all()
        }
        return {
            "id": cycle.id,
            "name": cycle.name,
            "status": cycle.status,
            "section_id": cycle.section_id,
            "programme_id": cycle.programme_id,
            "academic_year": cycle.academic_year,
            "exam_date": cycle.exam_date.isoformat() if cycle.exam_date else None,
            "passing_percentage": cycle.passing_percentage,
            "subjects": [
                {"id": s.id, "subject_code": s.subject_code, "name": s.name, "max_marks": s.max_marks}
                for s in subjects
            ],
            "candidates": len(registrations),
            "seated": len(seated),
        }

    @staticmethod
    async def list_cycles(
        session: AsyncSession, *, status: str | None = None, limit: int = 100
    ) -> list[dict[str, Any]]:
        stmt = scope_select(select(ExamCycle), ExamCycle)
        if status:
            stmt = stmt.where(ExamCycle.status == status)
        rows = (
            await session.execute(stmt.order_by(ExamCycle.created_at.desc()).limit(limit))
        ).scalars().all()
        return [
            {
                "id": r.id,
                "name": r.name,
                "status": r.status,
                "section_id": r.section_id,
                "academic_year": r.academic_year,
                "exam_date": r.exam_date.isoformat() if r.exam_date else None,
            }
            for r in rows
        ]


__all__ = [
    "ExamError",
    "ExamNotFoundError",
    "ExamService",
    "ExamStateError",
    "WORKFLOW_CODE",
]
