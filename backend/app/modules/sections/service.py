import logging
from datetime import UTC, datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import joinedload

from app.core.database import get_session_factory
from app.core.tenancy.ids import tenant_scoped_id
from app.core.tenancy.repository import guard_fetch_or_none, scope_select
from app.models.department import Section
from app.models.enrollment import Enrollment
from app.models.user import User

logger = logging.getLogger(__name__)


class SectionService:
    @staticmethod
    async def list_sections(
        academic_year: str | None = None,
        semester: str | None = None,
        resource_ids: set[str] | None = None,
    ) -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            stmt = scope_select(select(Section), Section)
            if academic_year:
                stmt = stmt.where(Section.academic_year == academic_year)
            if semester:
                stmt = stmt.where(Section.semester == semester)
            if resource_ids:
                from sqlalchemy import select as _select

                from app.models.department import Program

                allowed_programs = (
                    await session.execute(
                        _select(Program.id).where(Program.department_id.in_(resource_ids))
                    )
                ).scalars().all()
                stmt = stmt.where(Section.program_id.in_(allowed_programs))
            stmt = stmt.order_by(Section.name)
            result = await session.execute(stmt)
            sections = result.scalars().all()

            out = []
            from app.core.tenancy.campus_scope import student_user_clause
            from app.models.student_profile import StudentProfile
            from app.models.user import User

            campus_clause = student_user_clause()
            for sec in sections:
                # ADMIN-003: roster counts use the same "active person"
                # predicate as the other people surfaces.
                count_result = await session.execute(
                    scope_select(
                        select(func.count(func.distinct(Enrollment.student_id)))
                        .select_from(Enrollment)
                        .join(User, User.id == Enrollment.student_id)
                        .where(
                            Enrollment.section_id == sec.id,
                            Enrollment.status == "active",
                            User.is_active.is_(True),  # noqa: E712
                            User.deleted_at.is_(None),
                        ),
                        Enrollment,
                    )
                )
                student_count = count_result.scalar() or 0
                roster_stmt = (
                    scope_select(
                        select(func.count(func.distinct(StudentProfile.user_id)))
                        .select_from(StudentProfile)
                        .join(User, User.id == StudentProfile.user_id)
                        .where(
                            StudentProfile.section_id == sec.id,
                            StudentProfile.deleted_at.is_(None),
                            User.is_active.is_(True),
                            User.deleted_at.is_(None),
                        ),
                        StudentProfile,
                    )
                )
                if campus_clause is not None:
                    roster_stmt = roster_stmt.where(campus_clause)
                roster_count = int((await session.execute(roster_stmt)).scalar() or 0)
                out.append(
                    {
                        "id": sec.id,
                        "name": sec.name,
                        "class_level": sec.class_level,
                        "program_id": sec.program_id,
                        "term_id": sec.term_id,
                        "batch_id": sec.batch_id,
                        "academic_year": sec.academic_year,
                        "semester": sec.semester,
                        "capacity": sec.capacity,
                        "color": sec.color,
                        "student_count": student_count,
                        "roster_count": roster_count,
                        "created_at": sec.created_at.isoformat() if sec.created_at else None,
                        "updated_at": sec.updated_at.isoformat() if sec.updated_at else None,
                    }
                )
            return out

    @staticmethod
    async def get_section_detail(section_id: str) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            section = guard_fetch_or_none(await session.get(Section, section_id))
            if not section:
                raise ValueError("SECTION_NOT_FOUND")

            # Unique students
            student_result = await session.execute(
                scope_select(select(
                    Enrollment.student_id,
                    func.count(func.distinct(Enrollment.course_code)).label("course_count"),
                ), Enrollment)
                .join(User, User.id == Enrollment.student_id)
                .where(
                    Enrollment.section_id == section_id,
                    Enrollment.status == "active",
                    User.is_active.is_(True),  # noqa: E712
                    User.deleted_at.is_(None),
                )
                .group_by(Enrollment.student_id)
            )
            student_rows = student_result.all()

            # Try to resolve student names from users table
            student_ids = [r.student_id for r in student_rows]
            student_names: dict[str, str] = {}
            if student_ids:
                from app.models.user import User

                name_result = await session.execute(
                    scope_select(select(User.id, User.name), User).where(User.id.in_(student_ids))
                )
                for row in name_result.all():
                    student_names[row.id] = row.name

            students = [
                {
                    "student_id": r.student_id,
                    "name": student_names.get(r.student_id, ""),
                    "course_count": r.course_count,
                }
                for r in student_rows
            ]

            # Subjects (courses enrolled in this section)
            subject_result = await session.execute(
                scope_select(select(
                    Enrollment.course_code,
                    func.count(func.distinct(Enrollment.student_id)).label("enrolled_count"),
                ), Enrollment)
                .where(
                    Enrollment.section_id == section_id,
                    Enrollment.status == "active",
                )
                .group_by(Enrollment.course_code)
            )
            subject_rows = subject_result.all()

            # Try to resolve course names
            course_codes = [r.course_code for r in subject_rows]
            course_names: dict[str, str] = {}
            if course_codes:
                from app.models.department import Course

                name_result = await session.execute(
                    scope_select(select(Course.code, Course.name), Course).where(Course.code.in_(course_codes))
                )
                for row in name_result.all():
                    course_names[row.code] = row.name

            subjects = [
                {
                    "course_code": r.course_code,
                    "course_name": course_names.get(r.course_code, ""),
                    "enrolled_count": r.enrolled_count,
                }
                for r in subject_rows
            ]

            # Timetable slots
            from app.models.enrollment import TimetableSlot

            slot_result = await session.execute(
                scope_select(select(TimetableSlot), TimetableSlot)
                .where(TimetableSlot.section_id == section_id)
                .order_by(TimetableSlot.day_of_week, TimetableSlot.start_time)
            )
            slots = []
            for slot in slot_result.scalars().all():
                slots.append(
                    {
                        "id": slot.id,
                        "course_code": slot.course_code,
                        "faculty_id": slot.faculty_id,
                        "room_id": slot.room_id,
                        "day_of_week": slot.day_of_week,
                        "start_time": slot.start_time.strftime("%H:%M")
                        if slot.start_time
                        else None,
                        "end_time": slot.end_time.strftime("%H:%M") if slot.end_time else None,
                        "slot_type": slot.slot_type,
                    }
                )

            # Faculty (from timetable slots, deduplicated)
            faculty_ids = list({s["faculty_id"] for s in slots if s.get("faculty_id")})
            faculty_names: dict[str, str] = {}
            if faculty_ids:
                from app.models.user import User

                name_result = await session.execute(
                    scope_select(select(User.id, User.name), User).where(User.id.in_(faculty_ids))
                )
                for row in name_result.all():
                    faculty_names[row.id] = row.name

            faculty = [
                {"faculty_id": fid, "name": faculty_names.get(fid, "")} for fid in faculty_ids
            ]

            return {
                "id": section.id,
                "name": section.name,
                "class_level": section.class_level,
                "program_id": section.program_id,
                "academic_year": section.academic_year,
                "semester": section.semester,
                "student_count": len(students),
                "term_id": section.term_id,
                "batch_id": section.batch_id,
                "created_at": section.created_at.isoformat() if section.created_at else None,
                "updated_at": section.updated_at.isoformat() if section.updated_at else None,
                "students": students,
                "subjects": subjects,
                "timetable_slots": slots,
                "faculty": faculty,
            }

    @staticmethod
    async def create_section(data: dict) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            existing = await session.execute(
                scope_select(select(Section), Section).where(
                    Section.name == data["name"],
                    Section.academic_year == data["academic_year"],
                    Section.semester == data["semester"],
                )
            )
            if existing.scalar_one_or_none():
                raise ValueError("SECTION_EXISTS")

            natural_id = f"{data['academic_year']}-{data['semester'][:3].upper()}-{data['name'].replace(' ', '').upper()[:10]}"
            now = datetime.now(UTC)
            from app.core.tenancy.repository import stamp_if_context

            section = Section(
                id="pending",
                program_id=data.get("program_id"),
                term_id=data.get("term_id"),
                batch_id=data.get("batch_id"),
                name=data["name"],
                class_level=data.get("class_level"),
                academic_year=data["academic_year"],
                semester=data["semester"],
                capacity=data.get("capacity"),
                color=data.get("color"),
                created_at=now,
                updated_at=now,
            )
            stamp_if_context(section)
            # Bare natural ids collide globally under sections_pkey; qualify
            # new ids with the tenant and keep the human name in `name`.
            section.id = tenant_scoped_id(
                str(section.institution_id or data.get("institution_id") or "unknown"),
                natural_id,
                max_len=50,
            )
            session.add(section)
            await session.commit()
            await session.refresh(section)

            return {
                "id": section.id,
                "name": section.name,
                "class_level": section.class_level,
                "program_id": section.program_id,
                "term_id": section.term_id,
                "batch_id": section.batch_id,
                "academic_year": section.academic_year,
                "semester": section.semester,
                "capacity": section.capacity,
                "color": section.color,
                "student_count": 0,
                "roster_count": 0,
            }

    @staticmethod
    async def update_section(section_id: str, data: dict) -> None:
        data = dict(data)
        expected = data.pop("expected_updated_at", None)
        factory = get_session_factory()
        async with factory() as session:
            section = guard_fetch_or_none(await session.get(Section, section_id))
            if not section:
                raise ValueError("SECTION_NOT_FOUND")

            # ADMIN-004: refuse a stale section save.
            if expected is not None and section.updated_at is not None:
                loaded = expected.replace(tzinfo=None) if expected.tzinfo else expected
                current = section.updated_at.replace(tzinfo=None) if section.updated_at.tzinfo else section.updated_at
                if current != loaded:
                    raise ValueError("VERSION_CONFLICT")

            for key, value in data.items():
                if value is not None and hasattr(section, key):
                    setattr(section, key, value)
            section.updated_at = datetime.now(UTC)
            await session.commit()

    @staticmethod
    async def delete_section(section_id: str) -> None:
        factory = get_session_factory()
        async with factory() as session:
            section = guard_fetch_or_none(await session.get(Section, section_id))
            if not section:
                raise ValueError("SECTION_NOT_FOUND")

            enroll_count = await session.execute(
                select(func.count())
                .select_from(Enrollment)
                .where(
                    Enrollment.section_id == section_id,
                    Enrollment.status == "active",
                )
            )
            if enroll_count.scalar() > 0:
                raise ValueError("SECTION_HAS_ENROLLMENTS")

            # A section that still owns student profiles or admissions cannot
            # be removed (their FKs reference it and deleting would strand them).
            from app.models.admission import Admission
            from app.models.student_profile import StudentProfile

            roster_count = await session.execute(
                select(func.count()).select_from(StudentProfile).where(
                    StudentProfile.section_id == section_id
                )
            )
            admission_count = await session.execute(
                select(func.count()).select_from(Admission).where(
                    Admission.section_id == section_id
                )
            )
            if (roster_count.scalar() or 0) > 0 or (admission_count.scalar() or 0) > 0:
                raise ValueError("SECTION_IN_USE")

            await session.delete(section)
            await session.commit()
