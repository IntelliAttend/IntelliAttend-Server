"""The attendance session factory.

Attendance is the product's spine, so it is the thing most worth building
once and reusing: a timetable slot, the session that runs in it, and
the records that fill it.

The session's lifecycle is the product's state machine -
`PREPARING → ACTIVE → SUBMITTED` - and every transition has a rule
attached (the OTP expires, the board must be the one that opens it, a
submission is refused while another is in flight). A test that wants to
exercise a rule should not have to know how to reach that state; it
should ask for it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, time
from typing import Any


@dataclass
class SessionSeed:
    """A seeded session, with the records that belong to it."""

    slot: Any
    session: Any
    students: list[Any] = field(default_factory=list)
    records: list[Any] = field(default_factory=list)

    @property
    def session_id(self) -> str:
        return self.session.id

    @property
    def course_code(self) -> str:
        return self.session.course_code

    def record_for(self, student) -> Any | None:
        for record in self.records:
            if record.student_id == student.id:
                return record
        return None


class AttendanceSessionFactory:
    """Builds timetable slots, sessions and attendance records."""

    def __init__(self, tenant, *, course_code: str = "CS101") -> None:
        self.tenant = tenant
        self.course_code = course_code
        self._slot_seq = 0

    async def slot(
        self,
        session,
        *,
        day_of_week: int = 1,
        # The tenant fixture already seeds 09:00; a second slot must occupy a
        # different time now that the DB enforces section/day/start uniqueness.
        start: time = time(10, 0),
        end: time = time(10, 50),
        faculty_id: str | None = None,
    ) -> Any:
        """A timetable slot - the place the session happens."""
        from app.models.enrollment import TimetableSlot

        self._slot_seq += 1
        slot = TimetableSlot(
            institution_id=self.tenant.institution_id,
            course_code=self.course_code,
            section_id=self.tenant.section_id,
            faculty_id=faculty_id or self.tenant.user_id("faculty"),
            room_id=self.tenant.room_id,
            day_of_week=day_of_week,
            start_time=start,
            end_time=end,
        )
        session.add(slot)
        await session.flush()
        return slot

    async def session(
        self,
        session,
        *,
        slot: Any = None,
        status: str = "PREPARING",
        on: date | None = None,
        faculty_id: str | None = None,
        session_type: str = "lecture",
    ) -> SessionSeed:
        """An attendance session, in the state the test needs.

        `status` is the product's own state machine vocabulary, so a
        test says "an ACTIVE session" rather than knowing how to drive
        one there.
        """
        from app.models.attendance_session import AttendanceRecord, AttendanceSession

        if slot is None:
            slot = await self.slot(session, faculty_id=faculty_id)

        started = on or date(2026, 11, 16)
        record = AttendanceSession(
            id=f"ses-{self.tenant.slug}-{self.course_code}-{self._slot_seq}",
            institution_id=self.tenant.institution_id,
            course_code=self.course_code,
            section_id=self.tenant.section_id,
            faculty_id=faculty_id or self.tenant.user_id("faculty"),
            room_id=self.tenant.room_id,
            slot_id=slot.id,
            session_type=session_type,
            academic_year=self.tenant.academic_year,
            semester=self.tenant.semester,
            term_id=self.tenant.term_id,
            status=status,
            verification_policy="otp",
            started_at=started,
            created_at=started,
        )
        session.add(record)
        await session.flush()

        seed = SessionSeed(slot=slot, session=record, students=list(self.tenant.students))

        if status in ("ACTIVE", "SUBMITTED"):
            # Every enrolled student gets a record: that is what the
            # board's grid shows, and what the submission aggregates.
            for index, student in enumerate(self.tenant.students):
                attendance = AttendanceRecord(
                    id=index + 1,
                    institution_id=self.tenant.institution_id,
                    session_id=record.id,
                    student_id=student.id,
                    status="unmarked",
                )
                session.add(attendance)
                seed.records.append(attendance)

        await session.flush()
        return seed

    async def mark(self, session, seed: SessionSeed, student, *, status: str = "present") -> Any:
        """Mark one student, and update the record in place."""
        record = seed.record_for(student)
        if record is None:
            raise KeyError(f"no attendance record for {student.id}")
        record.status = status
        await session.flush()
        return record
