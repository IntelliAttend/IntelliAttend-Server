"""
Clearance Axis Security Dependency for FastAPI.

Three-axis RBAC enforcement powered by Firebase Custom Claims:

    1. Cryptographically verify the Firebase ID Token
    2. Check Redis blacklist (instant revocation via bl_token:{uid})
    3. Validate clearance_axis match against required axis list
    4. Validate required scopes (if specified)
    5. Validate minimum clearance level (if specified)

Usage:
    @router.get("/api/v2/admin/rooms")
    async def list_rooms(
        ctx: ClearanceContext = Depends(verify_clearance_axis(
            required_axis=["infra"],
            required_scopes=["rooms:read"],
            min_clearance=2,
        )),
    ):
        # ctx.uid, ctx.clearance_axis, ctx.scopes available
        ...
"""

import logging
from collections.abc import Callable
from typing import Any

from fastapi import HTTPException, Security, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from firebase_admin import auth as firebase_auth
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.core import redis as redis_core
from app.core.database import get_db, get_session_factory
from app.models.user import User

logger = logging.getLogger(__name__)
security_scheme = HTTPBearer()


class ClearanceContext(BaseModel):
    """Decoded user identity and clearance attributes available to route handlers."""

    uid: str
    email: str | None = None
    clearance_axis: str | None = None
    scopes: list[str] = Field(default_factory=list)
    clearance: int = 0
    is_staff: bool = False
    raw_claims: dict[str, Any] = Field(default_factory=dict)


REDIS_BLACKLIST_PREFIX = "bl_token:"


def verify_clearance_axis(
    required_axis: list[str] | None = None,
    required_scopes: list[str] | None = None,
    min_clearance: int | None = None,
) -> Callable:
    """
    Returns a FastAPI dependency that enforces the clearance axis security model.

    Args:
        required_axis: List of allowed clearance axes (e.g. ["infra"]).
                       If None, axis check is skipped.
        required_scopes: List of required permission scopes (e.g. ["rooms:read"]).
                         If None, scope check is skipped.
        min_clearance: Minimum clearance level required (e.g. 2).
                       If None, clearance level check is skipped.

    Returns:
        FastAPI dependency callable returning ClearanceContext on success,
        or raising HTTPException (401/403) on failure.
    """

    async def dependency(
        credentials: HTTPAuthorizationCredentials = Security(security_scheme),
    ) -> ClearanceContext:
        token = credentials.credentials

        # ── Step 1: Cryptographically verify Firebase ID token ──────────────
        try:
            decoded = await _verify_token(token)
        except HTTPException:
            raise
        except Exception as exc:
            logger.error("Token verification failed: %s", exc)
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or expired token",
            )

        uid: str = decoded.get("uid", "")
        if not uid:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Token missing UID",
            )

        # Extract custom claims (included at top level of decoded token)
        clearance_axis: str | None = decoded.get("clearance_axis")
        scopes: list[str] = decoded.get("scopes") or []
        clearance: int = decoded.get("clearance") or 0
        is_staff: bool = bool(decoded.get("is_staff", False))

        # ── DB role lookup: always check for admin override ─────────────────
        # Grants admin/super_admin full access regardless of token claims,
        # so new scopes (like smartboards:read) work without updating Firebase.
        try:
            factory = get_session_factory()
            async with factory() as session:
                result = await session.execute(
                    select(User).where(User.firebase_uid == uid, User.is_active.is_(True))
                )
                user = result.scalar_one_or_none()
                if user and user.role in ("admin", "super_admin"):
                    if not clearance_axis:
                        clearance_axis = "infra"
                    scopes = ["*"]
                    clearance = 2
                    is_staff = True
                    logger.info(
                        "DB admin override for uid=%s (role=%s, axis=%s)",
                        uid,
                        user.role,
                        clearance_axis,
                    )
                elif user and user.role == "board":
                    if not clearance_axis:
                        clearance_axis = "academic"
                    if not scopes:
                        scopes = ["resources:read"]
                    if clearance < 1:
                        clearance = 1
                    is_staff = True
                    logger.info(
                        "DB board override for uid=%s (role=%s, axis=%s)",
                        uid,
                        user.role,
                        clearance_axis,
                    )
        except Exception as exc:
            logger.error("DB fallback lookup failed for uid=%s: %s", uid, exc)

        # ── Step 2: Redis blacklist check (instant revocation) ─────────────
        if redis_core.redis_client:
            try:
                blacklisted = await redis_core.redis_client.exists(f"{REDIS_BLACKLIST_PREFIX}{uid}")
                if blacklisted:
                    logger.warning("Blacklisted token rejected for uid=%s", uid)
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail="Account has been revoked",
                    )
            except HTTPException:
                raise
            except Exception as exc:
                logger.error("Redis blacklist check failed for uid=%s: %s", uid, exc)

        # ── Step 3: Clearance axis match ────────────────────────────────────
        if required_axis is not None:
            if not clearance_axis or clearance_axis not in required_axis:
                logger.warning(
                    "Axis mismatch: uid=%s has axis=%s, required=%s",
                    uid,
                    clearance_axis,
                    required_axis,
                )
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Insufficient clearance axis",
                )

        # ── Step 4: Required scopes check ───────────────────────────────────
        if required_scopes is not None:
            scopes_set = set(scopes)
            if "*" not in scopes_set:
                missing = [s for s in required_scopes if s not in scopes_set]
                if missing:
                    logger.warning(
                        "Missing scopes for uid=%s: missing=%s, have=%s",
                        uid,
                        missing,
                        scopes,
                    )
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail=f"Missing required scopes: {missing}",
                    )

        # ── Step 5: Clearance level check ───────────────────────────────────
        if min_clearance is not None:
            if clearance < min_clearance:
                logger.warning(
                    "Clearance level insufficient for uid=%s: has=%d, required=%d",
                    uid,
                    clearance,
                    min_clearance,
                )
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Insufficient clearance level",
                )

        return ClearanceContext(
            uid=uid,
            email=decoded.get("email"),
            clearance_axis=clearance_axis,
            scopes=scopes,
            clearance=clearance,
            is_staff=is_staff,
            raw_claims=decoded,
        )

    return dependency


async def _verify_token(token: str) -> dict[str, Any]:
    """
    Cryptographically verify a Firebase ID token.

    Runs the Firebase Admin SDK verify_id_token in a thread pool
    to avoid blocking the event loop (the SDK is synchronous).
    """
    import anyio

    try:
        return await anyio.to_thread.run_sync(firebase_auth.verify_id_token, token)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Invalid Firebase token: {exc}",
        )
    except firebase_auth.ExpiredIdTokenError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Firebase token has expired",
        )
    except firebase_auth.RevokedIdTokenError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Firebase token has been revoked",
        )
    except firebase_auth.CertificateFetchError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Unable to verify token: certificate fetch failed",
        )
    except firebase_auth.UserDisabledError:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User account has been disabled",
        )
