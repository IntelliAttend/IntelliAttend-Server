"""
Authentication dependency tiers — 100% Firebase-only user auth.

Tier 1 — get_authenticated_user:
  Firebase token valid + user exists in PostgreSQL.
  No auth_status check — allows pending/otp_verified/active through.
  Use for: /register/*, /auth/* (onboarding paths).

Tier 2 — get_active_user:
  Inherits Tier 1 + auth_status must be "active".
  Use for: /attendance/*, /student/*, /faculty/*, /ws (application paths).
"""

import logging

from cachetools import TTLCache
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from firebase_admin import auth as firebase_auth

from app.core.tenancy.repository import scope_select
from app.repositories.user_repository import UserRepository
from app.schemas.auth_schema import UserProfile

logger = logging.getLogger(__name__)

security_scheme = HTTPBearer()
auth_cache = TTLCache(maxsize=1000, ttl=300)


async def get_authenticated_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials = Depends(security_scheme),
) -> UserProfile:
    """Level 1: Firebase token valid + user exists in PostgreSQL.
    No auth_status check — pending/otp_verified/active all pass.
    """
    id_token = credentials.credentials

    cached = auth_cache.get(id_token)
    if cached:
        return cached  # type: ignore[no-any-return]

    try:
        decoded = firebase_auth.verify_id_token(id_token)
        uid = decoded.get("uid")
        email = decoded.get("email")

        if not uid:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={"message": "Invalid Firebase token: UID missing"},
            )

        # Platform operators resolve from `platform_admins` (no school row).
        if decoded.get("platform_admin"):
            from app.core.tenancy.platform_auth import resolve_platform_admin

            admin = await resolve_platform_admin(uid)
            if admin is None:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={"error_code": "PLATFORM_REQUIRED"},
                )
            platform_profile = UserProfile(
                id=admin.id,
                user_id=admin.id,
                name=admin.name,
                email=admin.email,
                role="super_admin",
                auth_status=admin.status,
                section_id=None,
                institution_id=None,
                department_id=None,
            )
            auth_cache[id_token] = platform_profile
            request.state.user_id = uid
            return platform_profile

        repo = UserRepository()
        user = await repo.get_user_by_firebase_uid(uid)

        # One-time linking only: an account that has never been linked
        # (firebase_uid NULL) may be found by the token's verified email.
        # The tenant still comes from the row — never from the email domain.
        if not user and email:
            candidate = await repo.get_user_by_email(email)
            if candidate is not None and not getattr(candidate, "firebase_uid", None):
                user = candidate

        if not user:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={"message": "User profile not found. Please complete registration."},
            )

        if not user.firebase_uid and uid:
            await repo.backfill_firebase_uid(user.id, uid)

        user_profile = UserProfile(
            id=user.id,
            user_id=user.id,
            name=user.name,
            email=user.email,
            role=user.role,
            auth_status=user.auth_status or "pending",
            section_id=None,
            institution_id=user.institution_id,
            department_id=user.department_id,
        )

        if user.role == "student":
            from sqlalchemy import select

            from app.core.database import get_session_factory
            from app.models.student_profile import StudentProfile

            factory = get_session_factory()
            async with factory() as session:
                result = await session.execute(
                    scope_select(select(StudentProfile), StudentProfile).where(StudentProfile.user_id == user.id)
                )
                sp = result.scalar_one_or_none()
                if sp:
                    if sp.section_id:
                        user_profile.section_id = sp.section_id
                    if sp.department_id:
                        user_profile.department_id = sp.department_id

        if user.role == "faculty":
            from sqlalchemy import select

            from app.core.database import get_session_factory
            from app.models.faculty_profile import FacultyProfile

            factory = get_session_factory()
            async with factory() as session:
                result = await session.execute(
                    scope_select(select(FacultyProfile), FacultyProfile).where(FacultyProfile.user_id == user.id)
                )
                fp = result.scalar_one_or_none()
                if fp and fp.department_id:
                    user_profile.department_id = fp.department_id

        if user.role == "board":
            from sqlalchemy import select

            from app.core.database import get_session_factory
            from app.models.board_profile import BoardProfile

            factory = get_session_factory()
            async with factory() as session:
                result = await session.execute(
                    scope_select(select(BoardProfile), BoardProfile).where(BoardProfile.user_id == user.id)
                )
                bp = result.scalar_one_or_none()
                if bp and bp.room_id:
                    user_profile.board_id = user.id
                    user_profile.room_id = bp.room_id
                    user_profile.classroom_id = bp.room_id

        # Tenancy choke point: bind this request to the user's institution
        # before returning. Mismatch / suspension fail closed (403).
        from app.core.tenancy.context import resolve_tenant_context, set_tenant_context
        from app.core.tenancy.errors import TenantMismatchError, TenantSuspendedError

        try:
            tenant_context = await resolve_tenant_context(user, decoded)
        except TenantMismatchError:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "error_code": "TENANT_MISMATCH",
                    "message": "Token tenant does not match the user record.",
                },
            ) from None
        except TenantSuspendedError:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "error_code": "TENANT_SUSPENDED",
                    "message": "This institution is suspended — access denied.",
                },
            ) from None
        if tenant_context.tenant_id:
            set_tenant_context(tenant_context)

        auth_cache[id_token] = user_profile
        request.state.user_id = email or uid
        return user_profile

    except HTTPException:
        raise
    except Exception as e:
        import logging as _log

        _log.getLogger("deps.debug").error(
            "TOKEN_VERIFY_FAILED error=%s type=%s", e, type(e).__name__, exc_info=True
        )
        logger.error("Firebase Auth Error: %s", e)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"message": "Could not validate credentials. Invalid or expired token."},
        )


async def get_active_user(
    current_user: UserProfile = Depends(get_authenticated_user),
) -> UserProfile:
    """Level 2: Inherits Level 1 + auth_status must be 'active', not soft-deleted, not disabled."""
    import logging as _dbg

    _dbg.getLogger("deps.debug").warning(
        "get_active_user: uid=%s role=%s status=%s",
        current_user.id,
        current_user.role,
        current_user.auth_status,
    )
    if current_user.auth_status != "active":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error_code": "ACCOUNT_INACTIVE",
                "message": f"Account is not active (status: {current_user.auth_status}). "
                "Please complete registration.",
            },
        )
    # Platform operators have no `users` row — their status was already
    # validated in get_authenticated_user. Never look them up in `users`.
    if current_user.role == "super_admin" and current_user.institution_id is None:
        return current_user
    repo = UserRepository()
    user = await repo.get_by_id(current_user.id)
    if user is None or user.deleted_at is not None or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error_code": "ACCOUNT_DISABLED",
                "message": "This account has been disabled or deleted.",
            },
        )
    return current_user
