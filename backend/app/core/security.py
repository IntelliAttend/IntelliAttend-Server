"""
Security utilities - JWT, password hashing, RBAC
"""

import hashlib
import logging
import uuid
from datetime import datetime, timedelta

import anyio
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose import JWTError, jwt
from passlib.context import CryptContext

from app.core.config import settings
from app.schemas.auth_schema import UserProfile

logger = logging.getLogger(__name__)
pwd_context = CryptContext(schemes=["pbkdf2_sha256"], deprecated="auto")
security = HTTPBearer()
security_optional = HTTPBearer(auto_error=False)


from cachetools import TTLCache

# Cache for get_current_user results to speed up repeated requests
# Key: id_token, Value: UserProfile
# TTL: 300 seconds (5 minutes), Max Size: 1000 active sessions
auth_cache = TTLCache(maxsize=1000, ttl=300)


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify a password against its hash (Sync)"""
    return pwd_context.verify(plain_password, hashed_password)


async def verify_password_async(plain_password: str, hashed_password: str) -> bool:
    """Verify a password against its hash (Async - Offloaded to thread)"""
    return await anyio.to_thread.run_sync(pwd_context.verify, plain_password, hashed_password)


def get_password_hash(password: str) -> str:
    """Hash a password using pbkdf2_sha256 (Sync)"""
    return pwd_context.hash(password)


async def get_password_hash_async(password: str) -> str:
    """Hash a password using pbkdf2_sha256 (Async - Offloaded to thread)"""
    return await anyio.to_thread.run_sync(pwd_context.hash, password)


def create_reset_token(data: dict, expires_delta: timedelta | None = None) -> str:
    """Create a short-lived password reset token using a dedicated secret."""
    to_encode = data.copy()
    expire = datetime.utcnow() + (expires_delta or timedelta(minutes=15))
    to_encode.update({"exp": expire, "type": "password_reset", "jti": str(uuid.uuid4())})
    return jwt.encode(to_encode, settings.RESET_TOKEN_SECRET, algorithm=settings.JWT_ALGORITHM)


def decode_reset_token(token: str) -> dict:
    """Decode and verify a password reset token."""
    try:
        return jwt.decode(token, settings.RESET_TOKEN_SECRET, algorithms=[settings.JWT_ALGORITHM])
    except JWTError as e:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail=f"Invalid reset token: {str(e)}"
        )


def create_access_token(data: dict, expires_delta: timedelta | None = None) -> str:
    """Create a JWT access token"""
    to_encode = data.copy()

    if expires_delta:
        expire = datetime.utcnow() + expires_delta
    else:
        expire = datetime.utcnow() + timedelta(seconds=settings.JWT_EXPIRES_IN)

    # Allow data to override the default "access" type if specified
    token_type = to_encode.get("type", "access")
    to_encode.update({"exp": expire, "type": token_type, "jti": str(uuid.uuid4())})
    return jwt.encode(to_encode, settings.JWT_SECRET, algorithm=settings.JWT_ALGORITHM)


def create_refresh_token(data: dict) -> str:
    """Create a JWT refresh token with longer expiration"""
    to_encode = data.copy()
    expire = datetime.utcnow() + timedelta(seconds=settings.JWT_REFRESH_EXPIRES_IN)
    to_encode.update({"exp": expire, "type": "refresh", "jti": str(uuid.uuid4())})
    return jwt.encode(to_encode, settings.JWT_SECRET, algorithm=settings.JWT_ALGORITHM)


def decode_token(token: str) -> dict:
    """Decode and verify a JWT token"""
    try:
        return jwt.decode(token, settings.JWT_SECRET, algorithms=[settings.JWT_ALGORITHM])
    except JWTError as e:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail=f"Invalid token: {str(e)}"
        )


async def get_current_board(board_token: HTTPAuthorizationCredentials = Depends(security)) -> dict:
    """
    Dependency to get current authenticated SmartBoard from Firebase ID Token.
    SmartBoard authenticates with Firebase Auth directly (email + password),
    then presents the ID Token here. Maps Firebase UID back to SmartBoard in Firestore.

    Follows the standardized pattern used by faculty and student auth flows:
    Firebase Auth is the sole identity provider — no custom JWTs.
    """
    token = board_token.credentials

    try:
        from firebase_admin import auth as firebase_auth
        from app.core.firebase import db

        # 1. Verify Firebase ID Token (cryptographically signed by Firebase)
        decoded_token = firebase_auth.verify_id_token(token)
        uid = decoded_token.get("uid")
        if not uid:
            raise HTTPException(status_code=401, detail="Invalid Firebase token: UID missing")

        # 2. Check Firebase Auth account status
        try:
            firebase_user = firebase_auth.get_user(uid)
            if firebase_user.disabled:
                logger.warning("Disabled SmartBoard attempted API access: uid=%s", uid)
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={
                        "error_code": "ACCOUNT_DISABLED",
                        "message": "Board account has been disabled. Contact administration.",
                    },
                )
        except HTTPException:
            raise
        except Exception as fb_err:
            logger.warning("SmartBoard Firebase lookup failed for uid=%s: %s", uid, fb_err)
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={
                    "error_code": "ACCOUNT_DELETED",
                    "message": "Board account not found. Re-provision the board.",
                },
            )

        # 3. Resolve board by firebase_uid
        query = db.collection("smart_boards").where("firebase_uid", "==", uid).limit(1)
        docs = [d async for d in query.stream()]

        if not docs:
            logger.error("No smart_boards document found for firebase_uid=%s", uid)
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "error_code": "BOARD_NOT_FOUND",
                    "message": "SmartBoard not found in registry. Re-provision the board.",
                },
            )

        board_data = docs[0].to_dict()
        board_data["id"] = docs[0].id
        return board_data

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Board authentication failed: {e}")
        raise HTTPException(
            status_code=401,
            detail={"error_code": "AUTH_FAILED", "message": f"Board authentication failed: {str(e)}"}
        )


async def get_current_board_optional(
    board_token: HTTPAuthorizationCredentials = Depends(security_optional)
) -> dict | None:
    """
    Optional version of get_current_board.
    Returns None if no token is provided or if the token is invalid,
    allowing endpoints to fall back to hardware-based authentication.
    """
    if not board_token or not board_token.credentials:
        return None
    
    try:
        return await get_current_board(board_token)
    except HTTPException:
        return None
    except Exception as e:
        logger.debug(f"Optional board auth skipped: {e}")
        return None



from firebase_admin import auth as firebase_auth
from google.cloud.firestore import FieldFilter

from app.core.firebase import db


async def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials = Depends(security),
) -> UserProfile:
    """
    Dependency to get current authenticated user from Firebase ID Token with hardware binding check.
    Uses an in-memory TTL cache to minimize network latency for repeated requests.
    """
    id_token = credentials.credentials

    # 0. Cache lookup
    cached_user = auth_cache.get(id_token)
    if cached_user:
        return cached_user

    try:
        # 1. Verify the Firebase ID Token
        decoded_token = firebase_auth.verify_id_token(id_token)
        uid = decoded_token.get("uid")
        email = decoded_token.get("email")
        jti = decoded_token.get("jti")  # Firebase includes a unique JWT ID

        if not uid:
            logger.error(f"Firebase token verified but UID missing: {decoded_token}")
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={"message": "Invalid Firebase token: UID missing"},
            )

        # 1b. Check Firebase Auth account status — catches accounts disabled
        # or deleted in Firebase Console before their tokens naturally expire.
        try:
            firebase_user = firebase_auth.get_user(uid)
            if firebase_user.disabled:
                logger.warning(
                    "Disabled Firebase account attempted API access: uid=%s email=%s",
                    uid, email,
                )
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={
                        "error_code": "ACCOUNT_DISABLED",
                        "message": "Your account has been disabled. Please contact administration.",
                    },
                )
        except HTTPException:
            raise
        except Exception as fb_err:
            # UserNotFoundError or any other Firebase lookup failure.
            # Treat as deleted/missing account — revoke access.
            logger.warning(
                "Firebase account lookup failed for uid=%s email=%s: %s",
                uid, email, fb_err,
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={
                    "error_code": "ACCOUNT_DELETED",
                    "message": "Account not found. Please re-register.",
                },
            )

        # 2. Resolve User & Hardware Profile from Firestore
        # We need to find the user by firebase_uid to get their registered device_id
        # We also check 'email' as a fallback if firebase_uid isn't indexed yet
        user_data = None

        # Priority 1: firebase_uid lookup
        user_query = (
            db.collection("users")
            .where(filter=FieldFilter("firebase_uid", "==", uid))
            .limit(1)
            .stream()
        )
        async for doc in user_query:
            user_data = doc.to_dict()
            user_data["id"] = doc.id
            break

        if not user_data and email:
            # Priority 2: email lookup (for newly migrated users)
            email_query = (
                db.collection("users")
                .where(filter=FieldFilter("email", "==", email))
                .limit(1)
                .stream()
            )
            async for doc in email_query:
                user_data = doc.to_dict()
                user_data["id"] = doc.id
                # Backfill firebase_uid for future lookups
                await db.collection("users").document(doc.id).update({"firebase_uid": uid})
                logger.info(f"Backfilled firebase_uid for user {doc.id}")
                break

        if not user_data:
            # Fallback for students where ID might be the Roll Number
            if email and "@mrcet.ac.in" in email.lower():
                roll_number = email.split("@")[0].upper()
                user_doc = await db.collection("users").document(roll_number).get()
                if user_doc.exists:
                    user_data = user_doc.to_dict()
                    user_data["id"] = roll_number

        if not user_data:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={"message": "User profile not found. Please complete registration."},
            )

        # ----------------------------------------------------------------
        # 3. JTI Blacklist Check — was this specific token individually revoked?
        # ----------------------------------------------------------------
        from app.services.token_blacklist_service import TokenBlacklistService

        if jti and await TokenBlacklistService.is_token_blacklisted(jti):
            logger.warning(
                "Rejected blacklisted JTI for user %s (jti=%s)", user_data.get("id"), jti
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={"message": "Session has been revoked. Please log in again."},
            )

        # ----------------------------------------------------------------
        # 4. User-Level Global Revocation — kill switch set by the Action Engine
        # ----------------------------------------------------------------
        if await TokenBlacklistService.is_user_revoked(uid):
            logger.warning("Rejected globally revoked user %s (uid=%s)", user_data.get("id"), uid)
            # Also individually blacklist this JTI so it stays rejected
            # even after the global revocation key expires.
            if jti:
                from datetime import timedelta

                estimated_expiry = datetime.utcnow() + timedelta(seconds=settings.JWT_EXPIRES_IN)
                await TokenBlacklistService.blacklist_token(jti, estimated_expiry)
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={
                    "message": "Your account session has been terminated. Please log in again."
                },
            )

        # ----------------------------------------------------------------
        # 5. Account Status Enforcement — BLOCKED accounts are denied access
        # Unified: reads from 'account_status' (canonical) with fallback to
        # legacy 'status' field for backward compatibility during migration.
        # ----------------------------------------------------------------
        account_status = user_data.get("account_status") or user_data.get("status", "ACTIVE")
        if account_status == "BLOCKED":
            logger.warning(
                "Blocked account attempted API access: user=%s uid=%s",
                user_data.get("id"),
                uid,
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "error_code": "ACCOUNT_SUSPENDED",
                    "message": "Your account has been suspended due to a security violation. "
                    "Please contact administration.",
                },
            )

        # ----------------------------------------------------------------
        # 6. Zero-Trust Hardware Binding Enforcement (INT-QR-IDENTITY-001)
        # Every request must match the device_id registered during the OTP process
        # ----------------------------------------------------------------
        registered_device_id = user_data.get("device_id")
        if registered_device_id:
            request_device_id = request.headers.get("X-Device-ID")

            if not request_device_id:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail={"message": "Hardware identity required: Missing X-Device-ID header"},
                )

            # Strict comparison (No hashing needed if stored as plain device_id,
            # or hash if preferred. Here we assume registration saved it as is.)
            if request_device_id != registered_device_id:
                # Security Alert: Potential account sharing or session hijack
                from app.services.audit_service import AuditService

                await AuditService.log_action(
                    actor_id=user_data["id"],
                    action_type="HARDWARE_MISMATCH",
                    resource="AUTH",
                    resource_id=user_data["id"],
                    details={
                        "expected": registered_device_id,
                        "received": request_device_id,
                        "ip": request.client.host if request.client else "Unknown",
                    },
                )
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail={
                        "message": "Security violation: Hardware mismatch. Use your registered device."
                    },
                )

        user_profile = UserProfile(
            id=user_data["id"],
            user_id=user_data["id"],
            name=user_data.get("name", "User"),
            email=email or user_data.get("email", ""),
            role=user_data.get("role", "student"),
            section_id=user_data.get("section_id"),
        )

        # 7. Store in cache before returning
        auth_cache[id_token] = user_profile
        return user_profile
    except HTTPException:
        raise  # Re-raise already-handled HTTP exceptions
    except Exception as e:
        logger.error(f"Firebase Auth Error: {e}")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"message": f"Could not validate Firebase credentials: {str(e)}"},
        )


def role_checker(required_roles: list[str]):
    """
    RBAC dependency factory - creates dependency that checks user's role

    Usage:
        @router.post("/admin-only", dependencies=[Depends(role_checker(["admin"]))])
        async def admin_endpoint():
            ...

    Args:
        required_roles: List of roles allowed to access the endpoint

    Returns:
        Dependency function that validates user role
    """

    async def check_role(current_user: UserProfile = Depends(get_current_user)) -> UserProfile:
        """Check if current user's role is in required roles"""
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
