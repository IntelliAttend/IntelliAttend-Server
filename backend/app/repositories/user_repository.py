"""
User Repository — PostgreSQL queries for user identity + profile lookups.
"""

import logging
from typing import Any, cast

from sqlalchemy import or_, select

from app.core.tenancy.repository import guard_fetch_or_none, scope_select
from app.models.department import Section
from app.models.student_profile import StudentProfile
from app.models.user import User
from app.repositories.base_repository import BaseRepository

logger = logging.getLogger(__name__)


class UserRepository(BaseRepository[User]):
    """Repository for user identity data."""

    model_class = User

    async def get_user_by_firebase_uid(self, uid: str) -> User | None:
        """DEPRECATED (Phase 1): single-row UID lookup, ambiguous for multi-unit users."""
        return await self.find_one(firebase_uid=uid)

    async def get_user_by_firebase_uid_and_institution(
        self, uid: str, institution_id: str
    ) -> User | None:
        """Tenant-scoped UID lookup (authoritative for multi-unit users)."""
        async with self.session_factory() as session:
            stmt = select(User).where(
                User.firebase_uid == uid, User.institution_id == institution_id
            )
            result = await session.execute(stmt)
            return cast(User | None, result.scalar_one_or_none())

    async def get_users_by_firebase_uid(self, uid: str) -> list[User]:
        """All user rows linked to one Firebase UID (across institutions)."""
        async with self.session_factory() as session:
            result = await session.execute(select(User).where(User.firebase_uid == uid))
            return cast(list[User], list(result.scalars().all()))

    async def get_user_by_email(self, email: str) -> User | None:
        """DEPRECATED (Phase 1): single-row email lookup, ambiguous across tenants."""
        async with self.session_factory() as session:
            from sqlalchemy import func

            stmt = select(User).where(func.lower(User.email) == email.strip().lower()).limit(1)
            result = await session.execute(stmt)
            return cast(User | None, result.scalar_one_or_none())

    async def get_user_by_email_and_institution(
        self, email: str, institution_id: str
    ) -> User | None:
        """Tenant-scoped email lookup (case-insensitive)."""
        async with self.session_factory() as session:
            from sqlalchemy import func

            stmt = select(User).where(
                func.lower(User.email) == email.strip().lower(),
                User.institution_id == institution_id,
            )
            result = await session.execute(stmt)
            return cast(User | None, result.scalar_one_or_none())

    async def get_users_by_email(self, email: str) -> list[User]:
        """All user rows sharing an email (across institutions)."""
        async with self.session_factory() as session:
            from sqlalchemy import func

            result = await session.execute(
                select(User).where(func.lower(User.email) == email.strip().lower())
            )
            return cast(list[User], list(result.scalars().all()))

    async def get_user_by_roll_number(self, roll_number: str) -> User | None:
        """Lookup by roll number via student_profiles join (case-insensitive)."""
        async with self.session_factory() as session:
            from sqlalchemy import func

            stmt = (
                scope_select(select(User), User)
                .join(StudentProfile, User.id == StudentProfile.user_id)
                .where(func.upper(StudentProfile.roll_number) == roll_number.strip().upper())
                .limit(1)
            )
            result = await session.execute(stmt)
            return cast(User | None, result.scalar_one_or_none())

    async def get_user_with_profile(self, user_id: str) -> dict[str, Any] | None:
        """Fetch a user + their role-specific profile as a flat dict."""
        async with self.session_factory() as session:
            user = guard_fetch_or_none(await session.get(User, user_id))
            if not user:
                return None
            data = {
                "id": user.id,
                "user_id": user.id,
                "email": user.email,
                "name": user.name,
                "role": user.role,
                "firebase_uid": user.firebase_uid,
                "is_active": user.is_active,
            }
            # Eager-load profile based on role
            if user.role == "student":
                from app.models.student_profile import StudentProfile as SP

                sp = await session.get(SP, user.id)
                if sp:
                    data["roll_number"] = sp.roll_number
                    data["section_id"] = sp.section_id
                    data["department_id"] = sp.department_id
                    data["program_id"] = sp.program_id
            elif user.role == "faculty":
                from app.models.faculty_profile import FacultyProfile as FP

                fp = await session.get(FP, user.id)
                if fp:
                    data["employee_id"] = fp.employee_id
                    data["designation"] = fp.designation
                    data["department_id"] = fp.department_id
            return data

    async def backfill_firebase_uid(self, user_id: str, firebase_uid: str) -> None:
        """Set firebase_uid for a user who was created before Firebase linking."""
        async with self.session_factory() as session:
            user = guard_fetch_or_none(await session.get(User, user_id))
            if user and not user.firebase_uid:
                user.firebase_uid = firebase_uid
                await session.commit()
                logger.info("Backfilled firebase_uid=%s for user=%s", firebase_uid, user_id)

    ALLOWED_UPDATE_FIELDS = frozenset(
        {
            "name",
            "phone",
            "email",
            "firebase_uid",
            "auth_status",
            "first_login_completed",
            "permission_revoked_at",
            "is_test_account",
            "is_active",
        }
    )

    async def update_user(self, user_id: str, updates: dict[str, Any]) -> None:
        """Update user fields. Only whitelisted fields are accepted."""
        async with self.session_factory() as session:
            user = guard_fetch_or_none(await session.get(User, user_id))
            if user:
                for key, value in updates.items():
                    if key not in self.ALLOWED_UPDATE_FIELDS:
                        logger.warning(
                            "Blocked attempt to update unpermitted field '%s' on user=%s",
                            key,
                            user_id,
                        )
                        continue
                    setattr(user, key, value)
                await session.commit()


class StudentRepository(BaseRepository[StudentProfile]):
    """Repository for student-specific data (kept for backward compatibility)."""

    model_class = StudentProfile

    async def get_student_by_roll_number(self, roll_number: str) -> StudentProfile | None:
        """Get student profile by roll number."""
        async with self.session_factory() as session:
            from sqlalchemy import select

            stmt = scope_select(select(StudentProfile), StudentProfile).where(
                StudentProfile.roll_number == roll_number.strip().upper()
            )
            result = await session.execute(stmt)
            return result.scalar_one_or_none()  # type: ignore[no-any-return]

    async def get_students_by_section(self, section_id: str) -> list[StudentProfile]:
        """Get all students in a section."""
        return await self.find_many(filters={"section_id": section_id})
