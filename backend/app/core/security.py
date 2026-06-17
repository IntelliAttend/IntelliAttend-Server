"""
Security utilities — Firebase token verification, PostgreSQL user lookup,
device binding enforcement, RBAC.
"""

import hashlib
import logging
import uuid
from datetime import UTC, datetime, timedelta

import anyio
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from firebase_admin import auth as firebase_auth
from jose import JWTError, jwt
from passlib.context import CryptContext
from cachetools import TTLCache

from app.core.config import settings
from app.schemas.auth_schema import UserProfile
from app.repositories.user_repository import UserRepository
from app.repositories.device_repository import DeviceRepository

logger = logging.getLogger(__name__)
pwd_context = CryptContext(schemes=["pbkdf2_sha256"], deprecated="auto")
security = HTTPBearer()

# In-memory token cache (300s TTL, 1000 entries)
auth_cache = TTLCache(maxsize=1000, ttl=300)


# ── Password Helpers ─────────────────────────────────────────────────────


def verify_password(plain_password: str, hashed_password: str) -> bool:
    return pwd_context.verify(plain_password, hashed_password)


async def verify_password_async(plain_password: str, hashed_password: str) -> bool:
    return await anyio.to_thread.run_sync(pwd_context.verify, plain_password, hashed_password)


def get_password_hash(password: str) -> str:
    return pwd_context.hash(password)


async def get_password_hash_async(password: str) -> str:
    return await anyio.to_thread.run_sync(pwd_context.hash, password)


# ── JWT ──────────────────────────────────────────────────────────────────


def create_access_token(data: dict, expires_delta: timedelta | None = None) -> str:
    to_encode = data.copy()
    expire = datetime.now(UTC) + (expires_delta or timedelta(seconds=settings.JWT_EXPIRES_IN))
    token_type = to_encode.get("type", "access")
    to_encode.update({"exp": expire, "type": token_type, "jti": str(uuid.uuid4())})
    return jwt.encode(to_encode, settings.JWT_SECRET, algorithm=settings.JWT_ALGORITHM)


def create_refresh_token(data: dict) -> str:
    to_encode = data.copy()
    expire = datetime.now(UTC) + timedelta(seconds=settings.JWT_REFRESH_EXPIRES_IN)
    to_encode.update({"exp": expire, "type": "refresh", "jti": str(uuid.uuid4())})
    return jwt.encode(to_encode, settings.JWT_SECRET, algorithm=settings.JWT_ALGORITHM)


def decode_token(token: str) -> dict:
    try:
        return jwt.decode(token, settings.JWT_SECRET, algorithms=[settings.JWT_ALGORITHM])
    except JWTError as e:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail=f"Invalid token: {str(e)}"
        )


# ── Identity & Authentication ────────────────────────────────────────────


async def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials = Depends(security),
) -> UserProfile:
    """
    Step 1: Identity verification.

    1. Verify Firebase ID token (Auth → Firebase Admin SDK)
    2. Look up user in PostgreSQL (firebase_uid → email → roll_number)
    3. Auto-backfill firebase_uid for pre-migration users
    4. JTI blacklist & account revocation check
    5. Build and cache UserProfile

    This does NOT check device binding — that is ``validate_device``.
    """
    id_token = credentials.credentials

    # 0. Cache lookup
    cached = auth_cache.get(id_token)
    if cached:
        return cached

    try:
        # 1. Verify Firebase ID token
        decoded = firebase_auth.verify_id_token(id_token)
        uid = decoded.get("uid")
        email = decoded.get("email")
        jti = decoded.get("jti")

        if not uid:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={"message": "Invalid Firebase token: UID missing"},
            )

        # 2. PostgreSQL user lookup with cascade fallback
        repo = UserRepository()
        user = await repo.get_user_by_firebase_uid(uid)

        if not user and email:
            user = await repo.get_user_by_email(email)

        if not user and email and "@mrcet.ac.in" in email.lower():
            roll = email.split("@")[0].upper()
            user = await repo.get_user_by_roll_number(roll)

        if not user:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={"message": "User profile not found. Please complete registration."},
            )

        # 3. Auto-backfill firebase_uid for pre-migration users
        if not user.firebase_uid and uid:
            await repo.backfill_firebase_uid(user.id, uid)

        # 4. Auth status enforcement — only active users can access APIs
        auth_status = getattr(user, "auth_status", "pending")
        if auth_status != "active":
            logger.warning("Blocked API access for user=%s auth_status=%s", user.id, auth_status)
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "error_code": "ACCOUNT_INACTIVE",
                    "message": f"Account is not active (status: {auth_status}). "
                               "Please complete registration.",
                },
            )

        # 5. JTI blacklist check
        from app.services.token_blacklist_service import TokenBlacklistService

        if jti and await TokenBlacklistService.is_token_blacklisted(jti):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={"message": "Session has been revoked. Please log in again."},
            )

        # 5. Global revocation check
        if await TokenBlacklistService.is_user_revoked(uid):
            if jti:
                estimated_expiry = datetime.now(UTC) + timedelta(seconds=settings.JWT_EXPIRES_IN)
                await TokenBlacklistService.blacklist_token(jti, estimated_expiry)
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={"message": "Your account session has been terminated. Please log in again."},
            )

        # 6. Build UserProfile from DB data
        user_profile = UserProfile(
            id=user.id,
            user_id=user.id,
            name=user.name,
            email=user.email,
            role=user.role,
            section_id=None,
        )

        # Enrich with student section_id if available
        if user.role == "student":
            from app.models.student_profile import StudentProfile
            from app.core.database import get_session_factory

            from sqlalchemy import select
            factory = get_session_factory()
            async with factory() as session:
                result = await session.execute(
                    select(StudentProfile).where(StudentProfile.user_id == user.id)
                )
                sp = result.scalar_one_or_none()
                if sp and sp.section_id:
                    user_profile.section_id = sp.section_id

        # 7. Cache + return
        auth_cache[id_token] = user_profile
        request.state.user_id = email or uid
        return user_profile

    except HTTPException:
        raise
    except Exception as e:
        logger.error("Firebase Auth Error: %s", e, exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"message": f"Could not validate Firebase credentials: {str(e)}"},
        )


# ── Device Trust Validation ──────────────────────────────────────────────


async def validate_device(
    request: Request,
    current_user: UserProfile = Depends(get_current_user),
) -> UserProfile:
    """
    Step 2: Device trust verification.

    Called after get_current_user. Checks that the X-Device-ID and
    X-Device-Fingerprint sent by the client match a registered device.

    If the device is not registered, returns 401 with a clear message.
    The client should then trigger the device registration flow.
    """
    device_id = request.headers.get("X-Device-ID")
    device_fp = request.headers.get("X-Device-Fingerprint")

    if not device_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"message": "Hardware identity required: Missing X-Device-ID header"},
        )

    repo = DeviceRepository()
    # Try fingerprint match first (old system stored SHA-256 hash as device_fingerprint)
    device = None
    if device_fp:
        device = await repo.get_by_user_and_fingerprint(current_user.id, device_fp)
    if not device:
        device = await repo.get_by_user_and_device_id(current_user.id, device_id)

    if not device:
        # Device is not registered — client should trigger registration flow
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={
                "error_code": "DEVICE_NOT_REGISTERED",
                "message": "This device is not registered to your account. "
                           "Please complete device registration.",
            },
        )

    if device.status == "suspended":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error_code": "DEVICE_SUSPENDED",
                "message": "This device has been suspended. Contact administration.",
            },
        )

    return current_user


# ── RBAC ─────────────────────────────────────────────────────────────────


def role_checker(required_roles: list[str]):
    """Dependency factory: validates current user's role."""

    async def check_role(
        current_user: UserProfile = Depends(get_current_user),
    ) -> UserProfile:
        if current_user.role not in required_roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "error_code": "INSUFFICIENT_PERMISSIONS",
                    "message": f"Required roles: {required_roles}. Your role: {current_user.role}",
                },
            )
        return current_user

    return check_role
