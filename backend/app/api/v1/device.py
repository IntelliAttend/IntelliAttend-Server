import logging

from fastapi import APIRouter, Depends, HTTPException, Request, status
from firebase_admin import auth as firebase_auth

from app.core.security import role_checker
from app.repositories.user_repository import UserRepository
from app.schemas.auth_schema import UserProfile
from app.schemas.device_schema import (
    DeviceHeartbeatRequest,
    DeviceLoginResponse,
    DeviceRegisterCompleteRequest,
)
from app.services.admin.accountable_device_service import AccountableDeviceService

router = APIRouter()
logger = logging.getLogger(__name__)


async def _extract_bearer_token(request: Request) -> str:
    """Extract Bearer token from Authorization header."""
    auth_header = request.headers.get("authorization", "")
    if not auth_header:
        logger.warning("device_login: No Authorization header at all. Headers: %s", dict(request.headers))
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"message": "Missing or invalid Authorization header"},
        )
    if not auth_header.startswith("Bearer "):
        logger.warning("device_login: Auth header does not start with 'Bearer ': %s", auth_header[:50])
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"message": "Missing or invalid Authorization header"},
        )
    return auth_header[7:]


async def _verify_firebase_and_get_user(id_token: str) -> UserProfile:
    """Verify Firebase token and return UserProfile from DB."""
    try:
        decoded = firebase_auth.verify_id_token(id_token)
    except Exception as e:
        logger.warning("device_login: Firebase verify_id_token failed: %s (%s)", e, type(e).__name__)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"message": f"Invalid Firebase token: {type(e).__name__}"},
        )
    uid = decoded.get("uid")
    email = decoded.get("email")

    if not uid:
        logger.warning("device_login: UID missing from decoded token. decoded keys=%s", list(decoded.keys()))
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"message": "Invalid Firebase token: UID missing"},
        )

    repo = UserRepository()
    user = await repo.get_user_by_firebase_uid(uid)
    logger.info("device_login: uid=%s email=%s user_by_uid=%s", uid, email, user.id if user else None)

    if not user and email:
        user = await repo.get_user_by_email(email)
        logger.info("device_login: user_by_email=%s", user.id if user else None)

    if not user:
        logger.warning("device_login: User not found for uid=%s email=%s", uid, email)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"message": "User not found for this Firebase token"},
        )

    user_profile = UserProfile(
        id=user.id,
        user_id=user.id,
        name=user.name,
        email=user.email,
        role=user.role,
        auth_status=user.auth_status or "pending",
        institution_id=user.institution_id,
    )

    if user.role == "board":
        from sqlalchemy import select

        from app.core.database import get_session_factory
        from app.models.board_profile import BoardProfile

        factory = get_session_factory()
        async with factory() as session:
            result = await session.execute(
                select(BoardProfile).where(BoardProfile.user_id == user.id)
            )
            bp = result.scalar_one_or_none()
            if bp and bp.room_id:
                user_profile.board_id = user.id
                user_profile.room_id = bp.room_id
                user_profile.classroom_id = bp.room_id

    return user_profile


async def _board_auth(request: Request) -> UserProfile:
    """Tier-1 board auth: Firebase token valid + user exists + role == board.

    Deliberately does NOT enforce auth_status == "active" here — that lets a
    reset/deregistered board re-register (the tier-2 gate would otherwise deadlock
    re-registration). Disabled/deleted boards are rejected inside the service layer.
    """
    import sys
    print(f"DEBUG_BOARD_AUTH: called, path={request.url.path}, headers={dict(request.headers)}", file=sys.stderr, flush=True)
    id_token = await _extract_bearer_token(request)
    user = await _verify_firebase_and_get_user(id_token)
    if user.role != "board":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error_code": "NOT_A_BOARD",
                "message": "Only SmartBoard accounts can use this endpoint.",
            },
        )
    return user


@router.post("/register/login", response_model=DeviceLoginResponse)
async def ignition_login(current_user: UserProfile = Depends(_board_auth)):
    """
    Step 1: Ignition Login.
    SmartBoard authenticates with Firebase Auth directly (email + password),
    presents the Firebase ID Token in Authorization header.
    Server verifies the token and checks registration status.
    """
    board_id = current_user.board_id or current_user.id

    board_data = {"board_id": board_id, "id": current_user.id}
    return await AccountableDeviceService.authenticate_board(board_data)


async def _optional_board_auth(
    request: Request,
) -> UserProfile | None:
    """Try Firebase board auth; return None if it fails (no header / bad token)."""
    try:
        id_token = await _extract_bearer_token(request)
        return await _verify_firebase_and_get_user(id_token)
    except HTTPException:
        return None


@router.post("/register/complete")
async def complete_hardware_binding(
    request: DeviceRegisterCompleteRequest,
    current_user: UserProfile | None = Depends(_optional_board_auth),
):
    """
    Step 3: Hardware Binding with comprehensive device specs.
    Validates smart_board_id in body matches the board from the verification_token.
    Works with or without Firebase auth — the verification_token proves identity.
    """
    if current_user:
        board_id = current_user.board_id or current_user.id
        if (request.smart_board_id or "").strip().upper() != (board_id or "").strip().upper():
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Board ID in request body does not match authenticated board.",
            )
    else:
        board_id = request.smart_board_id

    return await AccountableDeviceService.complete_registration(
        board_id=board_id,
        hardware_id=request.hardware_id,
        verification_token=request.verification_token,
        metadata=request.metadata,
    )


@router.post("/heartbeat")
async def device_heartbeat(
    request: DeviceHeartbeatRequest, current_user: UserProfile = Depends(role_checker(["board"]))
):
    """Phase 4: Operational Maintenance (Heartbeats)."""
    board_id = current_user.board_id or current_user.id
    return await AccountableDeviceService.record_heartbeat(board_id=board_id, heartbeat=request)
