import logging

from sqlalchemy import select

from app.core.database import get_session_factory
from app.models.department import Department
from app.models.faculty_profile import FacultyProfile
from app.models.user import User

logger = logging.getLogger(__name__)


class FacultyService:

    @staticmethod
    async def list_faculties(
        limit: int = 100,
        offset: int = 0,
        department: str | None = None,
    ) -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            stmt = (
                select(
                    User.id,
                    User.name,
                    User.email,
                    User.phone,
                    User.auth_status,
                    FacultyProfile.employee_id,
                    FacultyProfile.designation,
                    FacultyProfile.department_id,
                    Department.name.label("department_name"),
                )
                .outerjoin(FacultyProfile, User.id == FacultyProfile.user_id)
                .outerjoin(Department, FacultyProfile.department_id == Department.id)
                .where(User.role == "faculty", User.is_active == True)
                .order_by(User.name)
                .offset(offset)
                .limit(limit)
            )
            if department:
                stmt = stmt.where(Department.name == department)

            result = await session.execute(stmt)
            rows = result.all()

            return [
                {
                    "id": row.id,
                    "name": row.name,
                    "email": row.email,
                    "phone": row.phone or "",
                    "employee_id": row.employee_id or (row.email.split("@")[0] if row.email else ""),
                    "designation": row.designation or "",
                    "department_id": row.department_id,
                    "department": row.department_name,
                    "status": row.auth_status or "active",
                }
                for row in rows
            ]
