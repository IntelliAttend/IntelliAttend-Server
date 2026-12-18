import logging

from sqlalchemy import select

from app.core.database import get_session_factory
from app.core.tenancy.repository import guard_fetch_or_none, scope_select
from app.models.department import Department

logger = logging.getLogger(__name__)


class DepartmentService:
    @staticmethod
    async def list_departments() -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            stmt = scope_select(select(Department), Department).order_by(Department.id)
            result = await session.execute(stmt)
            rows = result.scalars().all()
            return [
                {
                    "id": r.id,
                    "institution_id": r.institution_id,
                    "name": r.name,
                    "code": r.code,
                }
                for r in rows
            ]

    @staticmethod
    async def create_department(data: dict, institution_id: str | None = None) -> dict:
        # Trusted tenant only — never the client-supplied value, and never a
        # hard-coded default institution.
        trusted = institution_id
        if not trusted:
            from app.core.tenancy.context import get_tenant_context

            ctx = get_tenant_context()
            trusted = ctx.tenant_id if ctx and ctx.tenant_id else None
        if not trusted:
            raise ValueError("TENANT_REQUIRED")
        claimed = data.get("institution_id")
        if claimed is not None and claimed != trusted:
            raise ValueError("TENANT_MISMATCH")
        factory = get_session_factory()
        async with factory() as session:
            # Check if exists
            stmt = scope_select(select(Department), Department).where(Department.id == data["id"])
            existing = (await session.execute(stmt)).scalar_one_or_none()
            if existing:
                raise ValueError("DEPARTMENT_EXISTS")

            dept = Department(
                id=data["id"],
                institution_id=trusted,
                name=data["name"],
                code=data["code"],
            )
            session.add(dept)
            await session.commit()
            logger.info("Created department %s", dept.id)
            return {
                "id": dept.id,
                "institution_id": dept.institution_id,
                "name": dept.name,
                "code": dept.code,
            }

    @staticmethod
    async def update_department(dept_id: str, data: dict) -> None:
        factory = get_session_factory()
        async with factory() as session:
            dept = guard_fetch_or_none(await session.get(Department, dept_id))
            if not dept:
                raise ValueError("DEPARTMENT_NOT_FOUND")

            if "name" in data:
                dept.name = data["name"]
            if "code" in data:
                dept.code = data["code"]

            await session.commit()
            logger.info("Updated department %s: %s", dept_id, data)

    @staticmethod
    async def delete_department(dept_id: str) -> None:
        factory = get_session_factory()
        async with factory() as session:
            dept = guard_fetch_or_none(await session.get(Department, dept_id))
            if not dept:
                raise ValueError("DEPARTMENT_NOT_FOUND")

            # Check if there are active programs referencing this department
            from app.models.department import Program

            prog_stmt = scope_select(select(Program), Program).where(Program.department_id == dept_id)
            program = (await session.execute(prog_stmt)).scalar_one_or_none()
            if program:
                raise ValueError("DEPARTMENT_HAS_PROGRAMS")

            await session.delete(dept)
            await session.commit()
            logger.info("Deleted department %s", dept_id)
