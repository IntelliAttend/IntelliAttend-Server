"""
Security utilities — Firebase token verification, PostgreSQL user lookup,
device binding enforcement, RBAC.

Authentication dependency tiers (defined in app.api.deps):
  Tier 1 — get_authenticated_user: token + user exists, no status check
  Tier 2 — get_active_user:        inherits Tier 1 + auth_status == "active"

This module re-exports get_current_user as an alias for get_active_user
for backward compatibility with all existing route files.
"""

import hashlib
import logging
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from firebase_admin import auth as firebase_auth
import jwt

from app.api.deps import get_active_user, get_authenticated_user
from app.core.config import settings
from app.repositories.device_repository import DeviceRepository
from app.repositories.user_repository import UserRepository
from app.schemas.auth_schema import UserProfile

logger = logging.getLogger(__name__)
security = HTTPBearer()


# ═══════════════════════════════════════════════════════════════════════════
# Re-export dependency tiers
# ═══════════════════════════════════════════════════════════════════════════
# get_current_user  — backward-compatible alias for get_active_user
#                     (used by all existing route files importing from
#                      app.core.security)
# get_authenticated_user  — Level 1 from app.api.deps for registration paths

get_current_user = get_active_user  # Level 2: active-only gate


# ═══════════════════════════════════════════════════════════════════════════
# Custom JWT — for SmartBoard, service-to-service, admin device tokens only.
# User authentication uses 100% Firebase ID tokens.
# ═══════════════════════════════════════════════════════════════════════════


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
        payload: dict = jwt.decode(token, settings.JWT_SECRET, algorithms=[settings.JWT_ALGORITHM])
        return payload
    except jwt.PyJWTError as e:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail=f"Invalid token: {str(e)}"
        )


# ═══════════════════════════════════════════════════════════════════════════
# Device Trust Validation
# ═══════════════════════════════════════════════════════════════════════════


async def validate_device(
    request: Request,
    current_user: UserProfile = Depends(get_current_user),
) -> UserProfile:
    """
    Device trust verification — checks X-Device-ID and X-Device-Fingerprint
    headers against registered devices.

    Called after get_current_user (Level 2: active-only).
    """
    device_id = request.headers.get("X-Device-ID")
    device_fp = request.headers.get("X-Device-Fingerprint")

    if not device_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"message": "Hardware identity required: Missing X-Device-ID header"},
        )

    repo = DeviceRepository()
    device = None
    if device_fp:
        device = await repo.get_by_user_and_fingerprint(current_user.id, device_fp)
    if not device:
        device = await repo.get_by_user_and_device_id(current_user.id, device_id)

    if not device:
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


# ═══════════════════════════════════════════════════════════════════════════
# RBAC — DEPRECATED, use app.core.authorization.authorize() instead
# ═══════════════════════════════════════════════════════════════════════════


def role_checker(required_roles: list[str]):
    """Dependency factory: validates current user's role.

    .. deprecated::
        Use ``from app.core.authorization import authorize`` instead.
        This function is retained for backward compatibility only.
    """
    import warnings

    warnings.warn(
        "role_checker is deprecated. Use authorize() from app.core.authorization instead.",
        DeprecationWarning,
        stacklevel=2,
    )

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
