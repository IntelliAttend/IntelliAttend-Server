import logging
from datetime import UTC, datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from app.core.database import get_session_factory
from app.core.tenancy.repository import scope_select
from app.models.department import Course, Section
from app.models.faculty_allocation import FacultyAllocation
from app.models.syllabus import Regulation
from app.models.user import User

logger = logging.getLogger(__name__)


def _trusted_tenant_id(explicit: str | None, data: dict) -> str:
    """Resolve the tenant for a write from trusted server context only.

    Order: explicit trusted parameter (router-derived from AuthContext) →
    the request's TenantContext. A client-supplied institution_id that
    disagrees is rejected, never silently stored.
    """
    trusted = explicit
    if not trusted:
        from app.core.tenancy.context import get_tenant_context

        ctx = get_tenant_context()
        trusted = ctx.tenant_id if ctx and ctx.tenant_id else None
    if not trusted:
        raise ValueError("TENANT_REQUIRED")
    claimed = data.get("institution_id")
    if claimed is not None and claimed != trusted:
        raise ValueError("TENANT_MISMATCH")
    return trusted


async def _require_tenant_ref(session, model, column, value, code: str) -> None:
    """Verify a referenced row exists *in this tenant* (scoped query)."""
    stmt = scope_select(select(model), model).where(column == value)
    if (await session.execute(stmt)).scalar_one_or_none() is None:
        raise ValueError(code)


class AllocationService:
    @staticmethod
    async def list_allocations(
        institution_id: str | None = None,
        faculty_id: str | None = None,
        course_code: str | None = None,
        section_id: str | None = None,
        semester: int | None = None,
        academic_year: str | None = None,
        is_active: bool = True,
        limit: int = 100,
        offset: int = 0,
    ) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            stmt = scope_select(select(FacultyAllocation), FacultyAllocation)
            # Count must be tenant-scoped exactly like the items query —
            # an unscoped count leaks other tenants' totals.
            count_stmt = scope_select(select(func.count(FacultyAllocation.id)), FacultyAllocation)

            if institution_id:
                stmt = stmt.where(FacultyAllocation.institution_id == institution_id)
                count_stmt = count_stmt.where(FacultyAllocation.institution_id == institution_id)
            if faculty_id:
                stmt = stmt.where(FacultyAllocation.faculty_id == faculty_id)
                count_stmt = count_stmt.where(FacultyAllocation.faculty_id == faculty_id)
            if course_code:
                stmt = stmt.where(FacultyAllocation.course_code == course_code)
                count_stmt = count_stmt.where(FacultyAllocation.course_code == course_code)
            if section_id:
                stmt = stmt.where(FacultyAllocation.section_id == section_id)
                count_stmt = count_stmt.where(FacultyAllocation.section_id == section_id)
            if semester is not None:
                stmt = stmt.where(FacultyAllocation.semester == semester)
                count_stmt = count_stmt.where(FacultyAllocation.semester == semester)
            if academic_year:
                stmt = stmt.where(FacultyAllocation.academic_year == academic_year)
                count_stmt = count_stmt.where(FacultyAllocation.academic_year == academic_year)
            if is_active is not None:
                stmt = stmt.where(FacultyAllocation.is_active == is_active)
                count_stmt = count_stmt.where(FacultyAllocation.is_active == is_active)

            total_result = await session.execute(count_stmt)
            total = total_result.scalar() or 0

            stmt = stmt.order_by(FacultyAllocation.created_at.desc())
            stmt = stmt.offset(offset).limit(limit)
            result = await session.execute(stmt)
            allocations = result.scalars().all()

            # Batch-resolve related entities
            faculty_ids = list({a.faculty_id for a in allocations})
            course_codes = list({a.course_code for a in allocations})
            section_ids = list({a.section_id for a in allocations})
            regulation_ids = list({a.regulation_id for a in allocations})

            faculty_map = {}
            if faculty_ids:
                f_stmt = scope_select(select(User), User).where(User.id.in_(faculty_ids))
                f_res = await session.execute(f_stmt)
                for u in f_res.scalars().all():
                    faculty_map[u.id] = u

            course_map = {}
            if course_codes:
                c_stmt = scope_select(select(Course), Course).where(Course.code.in_(course_codes))
                c_res = await session.execute(c_stmt)
                for c in c_res.scalars().all():
                    course_map[c.code] = c

            section_map = {}
            if section_ids:
                s_stmt = scope_select(select(Section), Section).where(Section.id.in_(section_ids))
                s_res = await session.execute(s_stmt)
                for s in s_res.scalars().all():
                    section_map[s.id] = s

            reg_map = {}
            if regulation_ids:
                r_stmt = scope_select(select(Regulation), Regulation).where(Regulation.id.in_(regulation_ids))
                r_res = await session.execute(r_stmt)
                for r in r_res.scalars().all():
                    reg_map[r.id] = r

            return {
                "total": total,
                "limit": limit,
                "offset": offset,
                "items": [
                    _serialize_allocation(a, faculty_map, course_map, section_map, reg_map)
                    for a in allocations
                ],
            }

    @staticmethod
    async def get_allocation(allocation_id: str) -> dict | None:
        factory = get_session_factory()
        async with factory() as session:
            stmt = scope_select(select(FacultyAllocation), FacultyAllocation).where(FacultyAllocation.id == allocation_id)
            result = await session.execute(stmt)
            alloc = result.scalar_one_or_none()
            if not alloc:
                return None

            faculty_map, course_map, section_map, reg_map = await _resolve_related(session, [alloc])
            return _serialize_allocation(alloc, faculty_map, course_map, section_map, reg_map)  # type: ignore[no-any-return]

    @staticmethod
    async def create_allocation(data: dict, institution_id: str | None = None) -> dict:
        trusted_tenant = _trusted_tenant_id(institution_id, data)
        factory = get_session_factory()
        async with factory() as session:
            # Referenced rows must belong to this tenant (no cross-tenant links).
            await _require_tenant_ref(session, User, User.id, data["faculty_id"], "FACULTY_NOT_FOUND")
            await _require_tenant_ref(session, Course, Course.code, data["course_code"], "COURSE_NOT_FOUND")
            await _require_tenant_ref(session, Section, Section.id, data["section_id"], "SECTION_NOT_FOUND")
            await _require_tenant_ref(session, Regulation, Regulation.id, data["regulation_id"], "REGULATION_NOT_FOUND")
            # Check for duplicate
            existing = await session.execute(
                scope_select(select(FacultyAllocation), FacultyAllocation).where(
                    FacultyAllocation.faculty_id == data["faculty_id"],
                    FacultyAllocation.course_code == data["course_code"],
                    FacultyAllocation.section_id == data["section_id"],
                    FacultyAllocation.academic_year == data["academic_year"],
                    FacultyAllocation.semester == data["semester"],
                )
            )
            if existing.scalar_one_or_none():
                raise ValueError(
                    "DUPLICATE: Allocation already exists for this faculty/course/section/semester"
                )

            now = datetime.now(UTC)
            alloc = FacultyAllocation(
                institution_id=trusted_tenant,
                faculty_id=data["faculty_id"],
                course_code=data["course_code"],
                section_id=data["section_id"],
                academic_year=data["academic_year"],
                semester=data["semester"],
                regulation_id=data["regulation_id"],
                is_primary=data.get("is_primary", True),
                is_active=True,
                created_at=now,
                updated_at=now,
            )
            session.add(alloc)
            await session.commit()
            await session.refresh(alloc)

            faculty_map, course_map, section_map, reg_map = await _resolve_related(session, [alloc])
            return _serialize_allocation(alloc, faculty_map, course_map, section_map, reg_map)  # type: ignore[no-any-return]

    @staticmethod
    async def bulk_create_allocations(data: dict, institution_id: str | None = None) -> list[dict]:
        trusted_tenant = _trusted_tenant_id(institution_id, data)
        created = []
        for section_id in data["section_ids"]:
            try:
                result = await AllocationService.create_allocation(
                    {
                        "institution_id": trusted_tenant,
                        "faculty_id": data["faculty_id"],
                        "course_code": data["course_code"],
                        "section_id": section_id,
                        "academic_year": data["academic_year"],
                        "semester": data["semester"],
                        "regulation_id": data["regulation_id"],
                        "is_primary": data.get("is_primary", True),
                    },
                    institution_id=trusted_tenant,
                )
                created.append(result)
            except ValueError:
                continue
        return created

    @staticmethod
    async def update_allocation(allocation_id: str, data: dict) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            stmt = scope_select(select(FacultyAllocation), FacultyAllocation).where(FacultyAllocation.id == allocation_id)
            result = await session.execute(stmt)
            alloc = result.scalar_one_or_none()
            if not alloc:
                raise ValueError("Allocation not found")

            # Tenant transfers are never accepted via update.
            if data.get("institution_id") not in (None, alloc.institution_id):
                raise ValueError("TENANT_MISMATCH")
            if data.get("faculty_id"):
                await _require_tenant_ref(session, User, User.id, data["faculty_id"], "FACULTY_NOT_FOUND")

            for key, value in data.items():
                if value is not None and hasattr(alloc, key):
                    setattr(alloc, key, value)

            alloc.updated_at = datetime.now(UTC)
            await session.commit()
            await session.refresh(alloc)

            faculty_map, course_map, section_map, reg_map = await _resolve_related(session, [alloc])
            return _serialize_allocation(alloc, faculty_map, course_map, section_map, reg_map)  # type: ignore[no-any-return]

    @staticmethod
    async def delete_allocation(allocation_id: str) -> bool:
        factory = get_session_factory()
        async with factory() as session:
            stmt = scope_select(select(FacultyAllocation), FacultyAllocation).where(FacultyAllocation.id == allocation_id)
            result = await session.execute(stmt)
            alloc = result.scalar_one_or_none()
            if not alloc:
                raise ValueError("Allocation not found")

            alloc.is_active = False
            alloc.updated_at = datetime.now(UTC)
            await session.commit()
            return True

    @staticmethod
    async def get_my_allocations(faculty_id: str, semester: int | None = None) -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            stmt = scope_select(select(FacultyAllocation), FacultyAllocation).where(
                FacultyAllocation.faculty_id == faculty_id,
                FacultyAllocation.is_active.is_(True),
            )
            if semester is not None:
                stmt = stmt.where(FacultyAllocation.semester == semester)
            stmt = stmt.order_by(FacultyAllocation.semester, FacultyAllocation.course_code)
            result = await session.execute(stmt)
            allocations = result.scalars().all()

            if not allocations:
                return []

            faculty_map, course_map, section_map, reg_map = await _resolve_related(
                session, allocations
            )
            return [
                _serialize_allocation(a, faculty_map, course_map, section_map, reg_map)
                for a in allocations
            ]


async def _resolve_related(session, allocations):
    faculty_ids = list({a.faculty_id for a in allocations})
    course_codes = list({a.course_code for a in allocations})
    section_ids = list({a.section_id for a in allocations})
    regulation_ids = list({a.regulation_id for a in allocations})

    faculty_map = {}
    if faculty_ids:
        f_res = await session.execute(scope_select(select(User), User).where(User.id.in_(faculty_ids)))
        for u in f_res.scalars().all():
            faculty_map[u.id] = u

    course_map = {}
    if course_codes:
        c_res = await session.execute(scope_select(select(Course), Course).where(Course.code.in_(course_codes)))
        for c in c_res.scalars().all():
            course_map[c.code] = c

    section_map = {}
    if section_ids:
        s_res = await session.execute(scope_select(select(Section), Section).where(Section.id.in_(section_ids)))
        for s in s_res.scalars().all():
            section_map[s.id] = s

    reg_map = {}
    if regulation_ids:
        r_res = await session.execute(scope_select(select(Regulation), Regulation).where(Regulation.id.in_(regulation_ids)))
        for r in r_res.scalars().all():
            reg_map[r.id] = r

    return faculty_map, course_map, section_map, reg_map


def _serialize_allocation(alloc, faculty_map, course_map, section_map, reg_map):
    faculty = faculty_map.get(alloc.faculty_id)
    course = course_map.get(alloc.course_code)
    section = section_map.get(alloc.section_id)
    regulation = reg_map.get(alloc.regulation_id)

    return {
        "id": alloc.id,
        "institution_id": alloc.institution_id,
        "faculty_id": alloc.faculty_id,
        "faculty_name": faculty.name if faculty else None,
        "faculty_email": faculty.email if faculty else None,
        "course_code": alloc.course_code,
        "course_name": course.name if course else None,
        "section_id": alloc.section_id,
        "section_name": section.name if section else None,
        "academic_year": alloc.academic_year,
        "semester": alloc.semester,
        "regulation_id": alloc.regulation_id,
        "regulation_code": regulation.code if regulation else None,
        "is_primary": alloc.is_primary,
        "is_active": alloc.is_active,
        "created_at": alloc.created_at.isoformat() if alloc.created_at else None,
        "updated_at": alloc.updated_at.isoformat() if alloc.updated_at else None,
    }
