"""
Security utilities — custom JWTs, device binding enforcement.

**There is one authentication path: `app.core.authorization.authorize`.**
The old `app.api/deps.py` chain (`get_authenticated_user` /
`get_active_user` / `get_current_user`) is gone. It cached tokens for
five minutes, and on a cache hit it returned before the tenant context
was set — so a route that paired it with `scope_select` behaved
differently depending on whether the token had been seen recently.
`authorize()` has no cache and always sets the tenant context.

What is left here is the part that is genuinely about *security
mechanics* rather than about who is calling: the custom JWTs used for
boards and service-to-service calls, and the device binding check.

Authentication dependency tiers (defined in app.core.authorization):
  Tier 1 — authorize(require_active=False): token + user exists, no status check
  Tier 2 — authorize():                   inherits Tier 1 + auth_status == "active"
"""

import hashlib
import logging
import uuid
from datetime import UTC, datetime, timedelta

import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from firebase_admin import auth as firebase_auth

from app.core.authorization import AuthContext, authorize
from app.core.config import settings
from app.repositories.device_repository import DeviceRepository

logger = logging.getLogger(__name__)
security = HTTPBearer()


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
    ctx: AuthContext = Depends(authorize()),
) -> AuthContext:
    """
    Device trust verification — checks X-Device-ID and X-Device-Fingerprint
    headers against registered devices.

    Called after authorize() (Level 2: active-only).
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
        device = await repo.get_by_user_and_fingerprint(ctx.user_id, device_fp)
    if not device:
        device = await repo.get_by_user_and_device_id(ctx.user_id, device_id)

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

    return ctx
