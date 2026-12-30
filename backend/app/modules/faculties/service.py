import logging
import secrets
import string
from datetime import UTC, datetime, timezone

from firebase_admin import auth as firebase_auth
from sqlalchemy import or_, select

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
        search: str | None = None,
        department_id: str | None = None,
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
            )
            from app.core.tenancy.campus_scope import staff_user_clause

            campus_cond = staff_user_clause()
            if campus_cond is not None:
                stmt = stmt.where(campus_cond)
            stmt = stmt.order_by(User.name).offset(offset).limit(limit)
            if department:
                stmt = stmt.where(Department.name == department)
            if department_id:
                stmt = stmt.where(FacultyProfile.department_id == department_id)
            if search and search.strip():
                like = f"%{search.strip()}%"
                stmt = stmt.where(
                    or_(
                        User.name.ilike(like),
                        User.email.ilike(like),
                        FacultyProfile.employee_id.ilike(like),
                    )
                )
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
            from app.core.tenancy.campus_scope import staff_user_clause

            campus_cond = staff_user_clause()
            if campus_cond is not None:
                stmt = stmt.where(campus_cond)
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
    async def create_faculty(
        data: dict, *, actor_id: str = "", institution_id: str = ""
    ) -> dict:
        """Create a faculty account with one-time credentials.

        Security rules: the user id is tenant-derived (never a caller-supplied
        global key), an existing Firebase identity is never adopted across
        tenants, and a failed database write rolls back the Firebase account.
        """
        factory = get_session_factory()
        now = datetime.now(UTC)
        fb_uid: str | None = None

        async with factory() as session:
            from app.core.identity import user_email_for

            local = data.get("employee_id") or data["email"].split("@")[0]
            user_id = await user_email_for(session, local, institution_id=institution_id or None)
            email = user_id
            existing = await session.execute(
                scope_select(select(User), User).where(User.email == email)
            )
            if existing.scalar_one_or_none():
                raise ValueError("EMAIL_EXISTS")

            temp_password = FacultyService._generate_temp_password()
            from app.services.admin.board_admin_service import BoardAdminService

            try:
                fb_user = firebase_auth.create_user(
                    email=email, password=temp_password, display_name=data["name"],
                )
                fb_uid = fb_user.uid
            except firebase_auth.EmailAlreadyExistsError as exc:
                # Never take over a Firebase account that may belong to a
                # different tenant — this is a cross-tenant account-linking
                # vector. Refuse and let the operator resolve it explicitly.
                raise ValueError("EMAIL_EXISTS") from exc
            except Exception as exc:
                raise ValueError(f"FIREBASE_CREATION_FAILED: {exc}") from exc

            if not BoardAdminService._verify_firebase_credentials(email, temp_password):
                firebase_auth.delete_user(fb_uid)
                fb_uid = None
                raise ValueError("CREDENTIAL_VERIFICATION_FAILED")

            try:
                user = User(
                    id=user_id,
                    email=email,
                    name=data["name"],
                    phone=data.get("phone", ""),
                    role="faculty",
                    institution_id=institution_id or None,
                    firebase_uid=fb_uid,
                    auth_status="pending",
                    is_active=True,
                    created_at=now,
                    updated_at=now,
                )
                session.add(user)
                await session.flush()

                from app.core.tenancy.audit import record_tenant_audit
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
                await record_tenant_audit(
                    session, institution_id=institution_id or "", actor_id=actor_id,
                    action="FACULTY_CREATED", target_id=user.id,
                    detail={"email": email, "department_id": data.get("department_id")},
                )
                await session.commit()
            except Exception:
                # Compensate: do not leave an orphan Firebase identity behind.
                if fb_uid:
                    try:
                        firebase_auth.delete_user(fb_uid)
                    except Exception:
                        logger.exception("could not roll back Firebase user %s", fb_uid)
                raise

        logger.info("Created faculty %s (%s) firebase_uid=%s", user_id, email, fb_uid)
        return {
            "id": user_id,
            "name": data["name"],
            "email": email,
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
        data = dict(data)
        expected = data.pop("expected_updated_at", None)
        factory = get_session_factory()
        async with factory() as session:
            user = guard_fetch_or_none(await session.get(User, faculty_id))
            if not user or user.role != "faculty":
                raise ValueError("FACULTY_NOT_FOUND")

            if "name" in data:
                user.name = data["name"]
            if "email" in data and data["email"] != user.email:
                # FACULTY-001: Firebase is the credential store. Writing a raw
                # email here without updating Firebase leaves identity and DB
                # divergent, so email changes go through a dedicated flow.
                raise ValueError("EMAIL_CHANGE_NOT_SUPPORTED")
            if "phone" in data:
                user.phone = data["phone"]

            fp_stmt = scope_select(select(FacultyProfile), FacultyProfile).where(FacultyProfile.user_id == faculty_id)
            fp = (await session.execute(fp_stmt)).scalar_one_or_none()
            if fp:
                # ADMIN-004: refuse a stale faculty save.
                if expected is not None and fp.updated_at is not None:
                    loaded = expected.replace(tzinfo=None) if expected.tzinfo else expected
                    current = fp.updated_at.replace(tzinfo=None) if fp.updated_at.tzinfo else fp.updated_at
                    if current != loaded:
                        raise ValueError("VERSION_CONFLICT")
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
