"""
Security utilities - JWT, password hashing, RBAC
"""

import uuid
import hashlib
from datetime import datetime, timedelta

from fastapi import Depends, HTTPException, status, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose import JWTError, jwt
from passlib.context import CryptContext

from app.core.config import settings
from app.schemas.auth_schema import UserProfile

pwd_context = CryptContext(schemes=["pbkdf2_sha256"], deprecated="auto")
security = HTTPBearer()


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify a password against its hash"""
    return pwd_context.verify(plain_password, hashed_password)


def get_password_hash(password: str) -> str:
    """Hash a password using pbkdf2_sha256"""
    return pwd_context.hash(password)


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


async def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials = Depends(security),
) -> UserProfile:
    """
    Dependency to get current authenticated user from JWT token with hardware binding check

    Args:
        request: The incoming request object
        credentials: HTTP Bearer token from request

    Returns:
        UserProfile of authenticated user

    Raises:
        HTTPException: If token invalid, blacklisted, or device mismatch
    """
    token = credentials.credentials

    try:
        payload = decode_token(token)
        user_id = payload.get("sub")
        role = payload.get("role")
        jti = payload.get("jti")
        token_dhsh = payload.get("dhsh")

        if not user_id or not role:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token payload"
            )
        
        # 1. Check if token is blacklisted
        from app.services.token_blacklist_service import TokenBlacklistService
        if jti and await TokenBlacklistService.is_token_blacklisted(jti):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED, detail="Token has been revoked"
            )

        # 2. Hardware Binding Enforcement (Zero-Trust)
        # If the token contains a device hash, the request must provide the matching hardware ID
        if token_dhsh:
            request_device_id = request.headers.get("X-Device-ID")
            if not request_device_id:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Hardware binding required: Missing X-Device-ID header"
                )
            
            # Verify the hash
            current_device_hash = hashlib.sha256(request_device_id.encode()).hexdigest()
            if current_device_hash != token_dhsh:
                # Log this as a potential session hijack attempt
                from app.services.audit_service import AuditService
                await AuditService.log_action(
                    actor_id=user_id,
                    action_type="SECURITY_ALERT",
                    resource="AUTH",
                    resource_id=user_id,
                    details={
                        "reason": "Hardware binding mismatch (potential session hijack)",
                        "ip": request.client.host if request.client else "Unknown"
                    }
                )
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Security violation: This session is bound to different hardware"
                )

        return UserProfile(
            id=user_id,
            user_id=user_id,
            name=payload.get("name", "Unknown"),
            email=payload.get("email", ""),
            role=role,
            section_id=payload.get("section_id"),
        )
    except JWTError as e:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Could not validate credentials: {str(e)}",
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
