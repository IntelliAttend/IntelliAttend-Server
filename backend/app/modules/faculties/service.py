import logging
import secrets
import string
from datetime import UTC, datetime, timezone

from firebase_admin import auth as firebase_auth
from sqlalchemy import select

from app.core.database import get_session_factory
from app.core.tenancy.repository import guard_fetch_or_none, scope_select
from app.models.department import Department
from app.models.faculty_profile import FacultyProfile
from app.models.user import User
from app.services.common.hydration_base import invalidate_hydration_cache

logger = logging.getLogger(__name__)


class FacultyService:
    @staticmethod
    async def list_faculties(
        limit: int = 100,
        offset: int = 0,
        department: str | None = None,
        resource_ids: set[str] | None = None,
    ) -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            stmt = (
                scope_select(select(
                    User.id,
                    User.name,
                    User.email,
                    User.phone,
                    User.auth_status,
                    FacultyProfile.employee_id,
                    FacultyProfile.designation,
                    FacultyProfile.department_id,
                    Department.name.label("department_name"),
                ), User)
                .outerjoin(FacultyProfile, User.id == FacultyProfile.user_id)
                .outerjoin(Department, FacultyProfile.department_id == Department.id)
                .where(User.role == "faculty", User.is_active == True)
                .order_by(User.name)
                .offset(offset)
                .limit(limit)
            )
            if department:
                stmt = stmt.where(Department.name == department)
            if resource_ids:
                stmt = stmt.where(FacultyProfile.department_id.in_(resource_ids))

            result = await session.execute(stmt)
            rows = result.all()

            return [
                {
                    "id": row.id,
                    "name": row.name,
                    "email": row.email,
                    "phone": row.phone or "",
                    "employee_id": row.employee_id
                    or (row.email.split("@")[0] if row.email else ""),
                    "designation": row.designation or "",
                    "department_id": row.department_id,
                    "department": row.department_name,
                    "status": row.auth_status or "active",
                }
                for row in rows
            ]

    @staticmethod
    async def get_faculty(faculty_id: str) -> dict | None:
        factory = get_session_factory()
        async with factory() as session:
            stmt = (
                scope_select(select(
                    User.id,
                    User.name,
                    User.email,
                    User.phone,
                    User.auth_status,
                    User.is_active,
                    FacultyProfile.employee_id,
                    FacultyProfile.designation,
                    FacultyProfile.department_id,
                    Department.name.label("department_name"),
                ), User)
                .outerjoin(FacultyProfile, User.id == FacultyProfile.user_id)
                .outerjoin(Department, FacultyProfile.department_id == Department.id)
                .where(User.id == faculty_id, User.role == "faculty")
            )
            row = (await session.execute(stmt)).one_or_none()
            if not row:
                return None

            return {
                "id": row.id,
                "name": row.name,
                "email": row.email,
                "phone": row.phone or "",
                "employee_id": row.employee_id or "",
                "designation": row.designation or "",
                "department_id": row.department_id,
                "department": row.department_name,
                "status": row.auth_status or "active",
                "is_active": row.is_active,
            }

    @staticmethod
    async def create_faculty(data: dict) -> dict:
        factory = get_session_factory()
        now = datetime.now(UTC)

        async with factory() as session:
            existing = await session.execute(scope_select(select(User), User).where(User.email == data["email"]))
            if existing.scalar_one_or_none():
                raise ValueError("EMAIL_EXISTS")

            user_id = data.get("employee_id") or data["email"].split("@")[0]

            user = User(
                id=user_id,
                email=data["email"],
                name=data["name"],
                phone=data.get("phone", ""),
                role="faculty",
                auth_status="pending",
                is_active=True,
                created_at=now,
                updated_at=now,
            )
            session.add(user)
            await session.flush()

            from app.core.tenancy.repository import stamp_if_context

            profile = FacultyProfile(
                user_id=user.id,
                employee_id=data.get("employee_id"),
                department_id=data.get("department_id"),
                designation=data.get("designation"),
                created_at=now,
                updated_at=now,
            )
            stamp_if_context(profile)
            session.add(profile)
            await session.commit()

        # Create Firebase Auth user with temporary password
        temp_password = FacultyService._generate_temp_password()
        try:
            fb_user = firebase_auth.create_user(
                email=data["email"],
                password=temp_password,
                display_name=data["name"],
            )
            # Backfill firebase_uid
            async with factory() as session:
                db_user = guard_fetch_or_none(await session.get(User, user_id))
                if db_user:
                    db_user.firebase_uid = fb_user.uid
                    await session.commit()
        except firebase_auth.EmailAlreadyExistsError:
            fb_user = firebase_auth.get_user_by_email(data["email"])
            firebase_auth.update_user(fb_user.uid, password=temp_password)
            async with factory() as session:
                db_user = guard_fetch_or_none(await session.get(User, user_id))
                if db_user:
                    db_user.firebase_uid = fb_user.uid
                    await session.commit()
        except Exception as e:
            logger.error("Failed to create Firebase user for %s: %s", data["email"], e)
            raise ValueError(f"FIREBASE_CREATION_FAILED: {e}")

        logger.info(
            "Created faculty %s (%s) firebase_uid=%s",
            user.id,
            user.email,
            fb_user.uid,
        )
        return {
            "id": user.id,
            "name": user.name,
            "email": user.email,
            "temporary_password": temp_password,
        }

    @staticmethod
    def _generate_temp_password(length: int = 12) -> str:
        chars = string.ascii_letters + string.digits
        password = "".join(secrets.choice(chars) for _ in range(length))
        # Ensure at least one uppercase, lowercase, digit
        if not any(c.isupper() for c in password):
            password = password[:1] + secrets.choice(string.ascii_uppercase) + password[1:]
        if not any(c.islower() for c in password):
            password = password[:2] + secrets.choice(string.ascii_lowercase) + password[2:]
        if not any(c.isdigit() for c in password):
            password = password + secrets.choice(string.digits)
        return password[:length]

    @staticmethod
    async def update_faculty(faculty_id: str, data: dict) -> None:
        factory = get_session_factory()
        async with factory() as session:
            user = guard_fetch_or_none(await session.get(User, faculty_id))
            if not user or user.role != "faculty":
                raise ValueError("FACULTY_NOT_FOUND")

            if "name" in data:
                user.name = data["name"]
            if "email" in data:
                existing = await session.execute(
                    scope_select(select(User), User).where(User.email == data["email"], User.id != faculty_id)
                )
                if existing.scalar_one_or_none():
                    raise ValueError("EMAIL_EXISTS")
                user.email = data["email"]
            if "phone" in data:
                user.phone = data["phone"]

            fp_stmt = scope_select(select(FacultyProfile), FacultyProfile).where(FacultyProfile.user_id == faculty_id)
            fp = (await session.execute(fp_stmt)).scalar_one_or_none()
            if fp:
                if "employee_id" in data:
                    fp.employee_id = data["employee_id"]
                if "department_id" in data:
                    fp.department_id = data["department_id"]
                if "designation" in data:
                    fp.designation = data["designation"]

            await session.commit()

        await invalidate_hydration_cache("faculty", faculty_id)
        logger.info("Updated faculty %s: %s", faculty_id, data)

    @staticmethod
    async def delete_faculty(faculty_id: str) -> None:
        factory = get_session_factory()
        async with factory() as session:
            user = guard_fetch_or_none(await session.get(User, faculty_id))
            if not user or user.role != "faculty":
                raise ValueError("FACULTY_NOT_FOUND")

            user.is_active = False
            user.deleted_at = datetime.now(UTC)

            fp_stmt = scope_select(select(FacultyProfile), FacultyProfile).where(FacultyProfile.user_id == faculty_id)
            fp = (await session.execute(fp_stmt)).scalar_one_or_none()
            if fp:
                fp.deleted_at = datetime.now(UTC)

            await session.commit()

        await invalidate_hydration_cache("faculty", faculty_id)
        logger.info("Soft-deleted faculty %s", faculty_id)
