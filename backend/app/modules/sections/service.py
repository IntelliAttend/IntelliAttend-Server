import logging
from datetime import UTC, datetime, timezone

from sqlalchemy import func, select

from app.core.database import get_session_factory
from app.models.department import Section
from app.models.enrollment import Enrollment

logger = logging.getLogger(__name__)


class SectionService:
    @staticmethod
    async def list_sections(
        academic_year: str | None = None,
        semester: str | None = None,
    ) -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            stmt = select(Section)
            if academic_year:
                stmt = stmt.where(Section.academic_year == academic_year)
            if semester:
                stmt = stmt.where(Section.semester == semester)
            stmt = stmt.order_by(Section.name)
            result = await session.execute(stmt)
            sections = result.scalars().all()

            out = []
            for sec in sections:
                count_result = await session.execute(
                    select(func.count(func.distinct(Enrollment.student_id)))
                    .select_from(Enrollment)
                    .where(
                        Enrollment.section_id == sec.id,
                        Enrollment.status == "active",
                    )
                )
                student_count = count_result.scalar() or 0
                out.append(
                    {
                        "id": sec.id,
                        "name": sec.name,
                        "program_id": sec.program_id,
                        "academic_year": sec.academic_year,
                        "semester": sec.semester,
                        "student_count": student_count,
                        "created_at": sec.created_at.isoformat() if sec.created_at else None,
                        "updated_at": sec.updated_at.isoformat() if sec.updated_at else None,
                    }
                )
            return out

    @staticmethod
    async def create_section(data: dict) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            existing = await session.execute(
                select(Section).where(
                    Section.name == data["name"],
                    Section.academic_year == data["academic_year"],
                    Section.semester == data["semester"],
                )
            )
            if existing.scalar_one_or_none():
                raise ValueError("SECTION_EXISTS")

            section_id = f"{data['academic_year']}-{data['semester'][:3].upper()}-{data['name'].replace(' ', '').upper()[:10]}"
            now = datetime.now(UTC).replace(tzinfo=None)
            section = Section(
                id=section_id,
                program_id=data.get("program_id"),
                name=data["name"],
                academic_year=data["academic_year"],
                semester=data["semester"],
                created_at=now,
                updated_at=now,
            )
            session.add(section)
            await session.commit()
            await session.refresh(section)

            return {
                "id": section.id,
                "name": section.name,
                "program_id": section.program_id,
                "academic_year": section.academic_year,
                "semester": section.semester,
                "student_count": 0,
            }

    @staticmethod
    async def update_section(section_id: str, data: dict) -> None:
        factory = get_session_factory()
        async with factory() as session:
            section = await session.get(Section, section_id)
            if not section:
                raise ValueError("SECTION_NOT_FOUND")

            for key, value in data.items():
                if value is not None and hasattr(section, key):
                    setattr(section, key, value)
            section.updated_at = datetime.now(UTC).replace(tzinfo=None)
            await session.commit()

    @staticmethod
    async def delete_section(section_id: str) -> None:
        factory = get_session_factory()
        async with factory() as session:
            section = await session.get(Section, section_id)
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

            await session.delete(section)
            await session.commit()
