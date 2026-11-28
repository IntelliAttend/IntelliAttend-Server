import logging
from datetime import UTC, datetime, timezone

from sqlalchemy import delete, func, select, update

from app.core.database import get_session_factory
from app.core.tenancy.repository import scope_select
from app.models.department import Course, Section
from app.models.enrollment import Enrollment
from app.models.faculty_allocation import FacultyAllocation
from app.models.student_profile import StudentProfile
from app.models.syllabus import (
    CourseOutcome,
    LabExperiment,
    Regulation,
    SubjectSyllabus,
    SubjectTextbook,
    SyllabusUnit,
    TopicCompletion,
)
from app.models.user import User

logger = logging.getLogger(__name__)


class SyllabusService:
    @staticmethod
    async def list_regulations() -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            stmt = scope_select(select(Regulation), Regulation).order_by(Regulation.effective_year.desc())
            result = await session.execute(stmt)
            regs = result.scalars().all()
            return [
                {
                    "id": r.id,
                    "code": r.code,
                    "name": r.name,
                    "institution_id": r.institution_id,
                    "effective_year": r.effective_year,
                    "total_credits": r.total_credits,
                    "min_attendance_pct": r.min_attendance_pct,
                    "condonation_min_pct": r.condonation_min_pct,
                    "duration_years": r.duration_years,
                    "max_years": r.max_years,
                    "grading_scale": r.grading_scale,
                    "min_cgpa": r.min_cgpa,
                    "program": r.program,
                }
                for r in regs
            ]

    @staticmethod
    async def get_subject_syllabus(course_code: str, regulation_code: str = "R22") -> dict | None:
        factory = get_session_factory()
        async with factory() as session:
            # Get regulation
            reg_stmt = scope_select(select(Regulation), Regulation).where(Regulation.code == regulation_code)
            reg_res = await session.execute(reg_stmt)
            reg = reg_res.scalar_one_or_none()
            if not reg:
                return None

            # Get base course
            course_stmt = scope_select(select(Course), Course).where(Course.code == course_code)
            course_res = await session.execute(course_stmt)
            course = course_res.scalar_one_or_none()
            if not course:
                return None

            # Get extended syllabus metadata
            syll_stmt = scope_select(select(SubjectSyllabus), SubjectSyllabus).where(
                SubjectSyllabus.course_code == course_code, SubjectSyllabus.regulation_id == reg.id
            )
            syll_res = await session.execute(syll_stmt)
            syll = syll_res.scalar_one_or_none()

            # Get units
            units_stmt = (
                scope_select(select(SyllabusUnit), SyllabusUnit)
                .where(
                    SyllabusUnit.course_code == course_code, SyllabusUnit.regulation_id == reg.id
                )
                .order_by(SyllabusUnit.unit_number)
            )
            units_res = await session.execute(units_stmt)
            units = units_res.scalars().all()

            # Get lab experiments
            labs_stmt = (
                scope_select(select(LabExperiment), LabExperiment)
                .where(
                    LabExperiment.course_code == course_code, LabExperiment.regulation_id == reg.id
                )
                .order_by(LabExperiment.week_number)
            )
            labs_res = await session.execute(labs_stmt)
            labs = labs_res.scalars().all()

            # Get textbooks
            books_stmt = (
                scope_select(select(SubjectTextbook), SubjectTextbook)
                .where(
                    SubjectTextbook.course_code == course_code,
                    SubjectTextbook.regulation_id == reg.id,
                )
                .order_by(SubjectTextbook.book_type, SubjectTextbook.serial_number)
            )
            books_res = await session.execute(books_stmt)
            books = books_res.scalars().all()

            # Get course outcomes
            cos_stmt = (
                scope_select(select(CourseOutcome), CourseOutcome)
                .where(
                    CourseOutcome.course_code == course_code, CourseOutcome.regulation_id == reg.id
                )
                .order_by(CourseOutcome.co_number)
            )
            cos_res = await session.execute(cos_stmt)
            cos = cos_res.scalars().all()

            return {
                "course_code": course.code,
                "name": course.name,
                "short_name": course.short_name,
                "credits": course.credits,
                "regulation": {
                    "id": reg.id,
                    "code": reg.code,
                    "name": reg.name,
                },
                "metadata": {
                    "subject_type": syll.subject_type if syll else "theory",
                    "year": syll.year if syll else 1,
                    "semester": syll.semester if syll else 1,
                    "semester_number": syll.semester_number if syll else 1,
                    "lectures_per_week": syll.lectures_per_week if syll else 0,
                    "tutorials_per_week": syll.tutorials_per_week if syll else 0,
                    "practicals_per_week": syll.practicals_per_week if syll else 0,
                    "max_marks_internal": syll.max_marks_internal if syll else 40,
                    "max_marks_external": syll.max_marks_external if syll else 60,
                    "is_mandatory_noncredit": syll.is_mandatory_noncredit if syll else False,
                    "is_elective": syll.is_elective if syll else False,
                    "elective_pool": syll.elective_pool if syll else None,
                    "introduction": syll.introduction if syll else None,
                    "prerequisites": syll.prerequisites if syll else None,
                }
                if syll
                else None,
                "units": [
                    {
                        "id": u.id,
                        "unit_number": u.unit_number,
                        "title": u.title,
                        "topics": u.topics,
                        "hours": u.hours,
                    }
                    for u in units
                ],
                "lab_experiments": [
                    {
                        "id": l.id,
                        "week_number": l.week_number,
                        "title": l.title,
                        "description": l.description,
                    }
                    for l in labs
                ],
                "textbooks": [
                    {
                        "id": b.id,
                        "book_type": b.book_type,
                        "serial_number": b.serial_number,
                        "title": b.title,
                        "authors": b.authors,
                        "publisher": b.publisher,
                        "edition": b.edition,
                        "url": b.url,
                    }
                    for b in books
                ],
                "course_outcomes": [
                    {
                        "id": c.id,
                        "co_number": c.co_number,
                        "description": c.description,
                        "bloom_level": c.bloom_level,
                    }
                    for c in cos
                ],
            }

    @staticmethod
    async def get_semester_syllabus(
        semester_number: int, regulation_code: str = "R22"
    ) -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            reg_stmt = scope_select(select(Regulation), Regulation).where(Regulation.code == regulation_code)
            reg_res = await session.execute(reg_stmt)
            reg = reg_res.scalar_one_or_none()
            if not reg:
                return []

            stmt = (
                scope_select(select(Course, SubjectSyllabus), Course)
                .join(SubjectSyllabus, Course.code == SubjectSyllabus.course_code)
                .where(
                    SubjectSyllabus.regulation_id == reg.id,
                    SubjectSyllabus.semester_number == semester_number,
                    Course.deleted_at.is_(None),
                )
                .order_by(Course.code)
            )
            result = await session.execute(stmt)
            rows = result.all()

            return [
                {
                    "course_code": row.Course.code,
                    "name": row.Course.name,
                    "short_name": row.Course.short_name,
                    "credits": row.Course.credits,
                    "subject_type": row.SubjectSyllabus.subject_type,
                    "year": row.SubjectSyllabus.year,
                    "semester": row.SubjectSyllabus.semester,
                    "lectures_per_week": row.SubjectSyllabus.lectures_per_week,
                    "tutorials_per_week": row.SubjectSyllabus.tutorials_per_week,
                    "practicals_per_week": row.SubjectSyllabus.practicals_per_week,
                    "is_mandatory_noncredit": row.SubjectSyllabus.is_mandatory_noncredit,
                    "is_elective": row.SubjectSyllabus.is_elective,
                }
                for row in rows
            ]

    @staticmethod
    async def get_topic_completions(section_id: str, course_code: str) -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            stmt = scope_select(select(TopicCompletion), TopicCompletion).where(
                TopicCompletion.section_id == section_id,
                TopicCompletion.course_code == course_code,
                TopicCompletion.is_completed.is_(True),
            )
            result = await session.execute(stmt)
            completions = result.scalars().all()
            return [
                {
                    "id": c.id,
                    "syllabus_unit_id": c.syllabus_unit_id,
                    "topic_index": c.topic_index,
                    "faculty_id": c.faculty_id,
                    "completed_at": c.completed_at,
                    "session_id": c.session_id,
                    "notes": c.notes,
                }
                for c in completions
            ]

    @staticmethod
    async def mark_topic_completion(
        syllabus_unit_id: str,
        topic_index: int,
        faculty_id: str,
        section_id: str,
        course_code: str,
        is_completed: bool = True,
        session_id: str | None = None,
        notes: str | None = None,
    ) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            # Check if record exists
            stmt = scope_select(select(TopicCompletion), TopicCompletion).where(
                TopicCompletion.syllabus_unit_id == syllabus_unit_id,
                TopicCompletion.topic_index == topic_index,
                TopicCompletion.section_id == section_id,
            )
            res = await session.execute(stmt)
            existing = res.scalar_one_or_none()

            now = datetime.now(UTC)

            if existing:
                existing.is_completed = is_completed
                existing.completed_at = now if is_completed else None
                existing.session_id = session_id
                existing.notes = notes
                existing.updated_at = now
            else:
                new_completion = TopicCompletion(
                    syllabus_unit_id=syllabus_unit_id,
                    topic_index=topic_index,
                    faculty_id=faculty_id,
                    section_id=section_id,
                    course_code=course_code,
                    is_completed=is_completed,
                    completed_at=now if is_completed else None,
                    session_id=session_id,
                    notes=notes,
                    created_at=now,
                    updated_at=now,
                )
                from app.core.tenancy.repository import stamp_if_context

                stamp_if_context(new_completion)
                session.add(new_completion)

            await session.commit()
            return {"success": True, "message": "Topic completion state synchronized successfully."}

    @staticmethod
    async def get_syllabus_progress(section_id: str, course_code: str) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            # Get total topics
            units_stmt = scope_select(select(SyllabusUnit), SyllabusUnit).where(SyllabusUnit.course_code == course_code)
            units_res = await session.execute(units_stmt)
            units = units_res.scalars().all()

            total_topics = 0
            unit_topics_count = {}
            for u in units:
                topics_len = len(u.topics)
                total_topics += topics_len
                unit_topics_count[u.id] = topics_len

            # Get completed topics
            comp_stmt = scope_select(select(TopicCompletion), TopicCompletion).where(
                TopicCompletion.section_id == section_id,
                TopicCompletion.course_code == course_code,
                TopicCompletion.is_completed.is_(True),
            )
            comp_res = await session.execute(comp_stmt)
            completions = comp_res.scalars().all()

            completed_count = len(completions)

            # Progress by unit
            unit_completed_count = {u.id: 0 for u in units}
            for c in completions:
                if c.syllabus_unit_id in unit_completed_count:
                    unit_completed_count[c.syllabus_unit_id] += 1

            units_progress = []
            for u in units:
                total = unit_topics_count[u.id]
                comp = unit_completed_count[u.id]
                pct = (comp / total * 100) if total > 0 else 0.0
                units_progress.append(
                    {
                        "unit_id": u.id,
                        "unit_number": u.unit_number,
                        "title": u.title,
                        "total_topics": total,
                        "completed_topics": comp,
                        "percentage": round(pct, 2),
                    }
                )

            total_pct = (completed_count / total_topics * 100) if total_topics > 0 else 0.0

            return {
                "section_id": section_id,
                "course_code": course_code,
                "total_topics": total_topics,
                "completed_topics": completed_count,
                "overall_percentage": round(total_pct, 2),
                "units": units_progress,
            }

    @staticmethod
    async def get_student_semester_subjects(student_id: str, semester: int) -> list[dict]:
        """
        Composite endpoint: returns all subjects for a student's semester
        with faculty names and aggregated topic progress.
        """
        factory = get_session_factory()
        async with factory() as session:
            # 1. Get student profile to find section_id
            profile_stmt = scope_select(select(StudentProfile), StudentProfile).where(StudentProfile.user_id == student_id)
            profile_res = await session.execute(profile_stmt)
            profile = profile_res.scalar_one_or_none()
            if not profile or not profile.section_id:
                return []

            section_id = profile.section_id

            # 2. Get enrollments for this student + semester
            enroll_stmt = scope_select(select(Enrollment), Enrollment).where(
                Enrollment.student_id == student_id,
                Enrollment.semester == str(semester),
                Enrollment.status == "active",
            )
            enroll_res = await session.execute(enroll_stmt)
            enrollments = enroll_res.scalars().all()

            if not enrollments:
                return []

            # 3. Batch-resolve courses, faculty allocations, and topic completions
            course_codes = list({e.course_code for e in enrollments})

            # Resolve courses
            course_map = {}
            if course_codes:
                c_res = await session.execute(scope_select(select(Course), Course).where(Course.code.in_(course_codes)))
                for c in c_res.scalars().all():
                    course_map[c.code] = c

            # Resolve subject syllabi (for metadata like subject_type, credits)
            syllabi_map = {}
            if course_codes:
                s_res = await session.execute(
                    scope_select(select(SubjectSyllabus), SubjectSyllabus).where(SubjectSyllabus.course_code.in_(course_codes))
                )
                for s in s_res.scalars().all():
                    syllabi_map[s.course_code] = s

            # Resolve faculty allocations for this section+semester
            alloc_map: dict[str, list] = {}
            if course_codes:
                a_res = await session.execute(
                    scope_select(select(FacultyAllocation), FacultyAllocation).where(
                        FacultyAllocation.section_id == section_id,
                        FacultyAllocation.course_code.in_(course_codes),
                        FacultyAllocation.semester == semester,
                        FacultyAllocation.is_active.is_(True),
                    )
                )
                for a in a_res.scalars().all():
                    # One course may have multiple allocations (primary + co-faculty)
                    if a.course_code not in alloc_map:
                        alloc_map[a.course_code] = []
                    alloc_map[a.course_code].append(a)

            # Resolve faculty names
            all_faculty_ids = set()
            for allocs in alloc_map.values():
                for a in allocs:
                    all_faculty_ids.add(a.faculty_id)

            faculty_map = {}
            if all_faculty_ids:
                f_res = await session.execute(scope_select(select(User), User).where(User.id.in_(all_faculty_ids)))
                for u in f_res.scalars().all():
                    faculty_map[u.id] = u

            # Resolve topic completions per course
            completions_map: dict[str, list] = {}
            if course_codes:
                comp_res = await session.execute(
                    scope_select(select(TopicCompletion), TopicCompletion).where(
                        TopicCompletion.section_id == section_id,
                        TopicCompletion.course_code.in_(course_codes),
                        TopicCompletion.is_completed.is_(True),
                    )
                )
                for c in comp_res.scalars().all():
                    if c.course_code not in completions_map:
                        completions_map[c.course_code] = []
                    completions_map[c.course_code].append(c)

            # Resolve total topics per course (from syllabus units)
            units_map: dict[str, list] = {}
            if course_codes:
                u_res = await session.execute(
                    scope_select(select(SyllabusUnit), SyllabusUnit).where(SyllabusUnit.course_code.in_(course_codes))
                )
                for u in u_res.scalars().all():
                    if u.course_code not in units_map:
                        units_map[u.course_code] = []
                    units_map[u.course_code].append(u)

            # 4. Build response
            result = []
            for enrollment in enrollments:
                code = enrollment.course_code
                course = course_map.get(code)
                syllabus = syllabi_map.get(code)
                allocs = alloc_map.get(code, [])
                completions = completions_map.get(code, [])
                units = units_map.get(code, [])

                # Calculate total topics
                total_topics = sum(len(u.topics) for u in units)

                # Calculate completed topics (deduplicate by unit+index)
                completed_indices = set()
                for c in completions:
                    completed_indices.add((c.syllabus_unit_id, c.topic_index))
                completed_topics = len(completed_indices)

                # Overall percentage
                percentage = (completed_topics / total_topics * 100) if total_topics > 0 else 0.0

                # Faculty info (primary first, then co-faculty)
                primary_faculty = None
                co_faculty = []
                for a in allocs:
                    faculty_user = faculty_map.get(a.faculty_id)
                    entry = {
                        "faculty_id": a.faculty_id,
                        "faculty_name": faculty_user.name if faculty_user else None,
                        "faculty_email": faculty_user.email if faculty_user else None,
                        "is_primary": a.is_primary,
                    }
                    if a.is_primary:
                        primary_faculty = entry
                    else:
                        co_faculty.append(entry)

                # Unit-wise progress
                unit_progress = []
                for u in sorted(units, key=lambda x: x.unit_number):
                    total = len(u.topics)
                    completed = sum(1 for idx in range(total) if (u.id, idx) in completed_indices)
                    unit_progress.append(
                        {
                            "unit_id": u.id,
                            "unit_number": u.unit_number,
                            "title": u.title,
                            "total_topics": total,
                            "completed_topics": completed,
                            "percentage": round((completed / total * 100) if total > 0 else 0.0, 2),
                        }
                    )

                result.append(
                    {
                        "course_code": code,
                        "course_name": course.name if course else None,
                        "short_name": course.short_name if course else None,
                        "credits": course.credits if course else None,
                        "subject_type": syllabus.subject_type if syllabus else "theory",
                        "section_id": section_id,
                        "primary_faculty": primary_faculty,
                        "co_faculty": co_faculty,
                        "topic_progress": {
                            "total_topics": total_topics,
                            "completed_topics": completed_topics,
                            "percentage": round(percentage, 2),
                            "units": unit_progress,
                        },
                    }
                )

            return result
