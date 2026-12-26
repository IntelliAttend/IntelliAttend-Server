import logging

from fastapi import APIRouter, Depends, HTTPException, Request, status
from firebase_admin import auth as firebase_auth

from app.core.authorization import AuthContext, authorize
from app.core.config import settings
from app.repositories.user_repository import UserRepository
from app.schemas.device_schema import (
    DeviceHeartbeatRequest,
    DeviceLoginResponse,
    DeviceRegisterCompleteRequest,
)
from app.services.admin.accountable_device_service import AccountableDeviceService

router = APIRouter()
logger = logging.getLogger(__name__)


async def _optional_board_auth(
    request: Request,
) -> AuthContext | None:
    """Try Firebase board auth; return None if it fails (no header / bad token).

    Used by /register/complete which works with or without Firebase auth —
    the verification_token proves identity.

    This is genuinely *optional* auth, which is why it does not go through
    `authorize()`: that dependency always demands a valid token. It returns
    the same AuthContext shape as everything else, so the route does not
    have to know which path produced it.
    """
    try:
        auth_header = request.headers.get("authorization", "")
        if not auth_header or not auth_header.startswith("Bearer "):
            return None
        id_token = auth_header[7:]
        decoded = firebase_auth.verify_id_token(
            id_token, clock_skew_seconds=settings.FIREBASE_CLOCK_SKEW_SECONDS
        )
        uid = decoded.get("uid")
        email = decoded.get("email")
        if not uid:
            return None

        repo = UserRepository()
        from app.services.auth_service import _resolve_login_user

        user = await _resolve_login_user(
            repo,
            uid,
            email,
            institution_id=(request.headers.get("x-institution-id") or "").strip() or None,
        )
        if not user:
            return None
        if getattr(user, "institution_id", None):
            from app.core.tenancy.lifecycle_gate import assert_tenant_live

            await assert_tenant_live(user.institution_id)

        return AuthContext(
            uid=uid,
            user_id=user.id,
            name=user.name,
            email=user.email,
            role=user.role,
            auth_status=user.auth_status or "pending",
            institution_id=user.institution_id,
            department_id=getattr(user, "department_id", None),
        )
    except Exception:
        return None


@router.post("/register/login", response_model=DeviceLoginResponse)
async def ignition_login(
    ctx: AuthContext = Depends(authorize(require_active=False)),
):
    """
    Step 1: Ignition Login.
    SmartBoard authenticates with Firebase Auth directly (email + password),
    presents the Firebase ID Token in Authorization header.
    Server verifies the token and checks registration status.

    Uses authorize(require_active=False) — no auth_status check, so
    pending/deregistered boards can re-register.
    """
    if ctx.role != "board":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error_code": "NOT_A_BOARD",
                "message": "Only SmartBoard accounts can use this endpoint.",
            },
        )

    board_id = ctx.board_id or ctx.user_id

    board_data = {"board_id": board_id, "id": ctx.user_id}
    return await AccountableDeviceService.authenticate_board(board_data)


@router.post("/register/complete")
async def complete_hardware_binding(
    request: DeviceRegisterCompleteRequest,
    ctx: AuthContext | None = Depends(_optional_board_auth),
):
    """
    Step 3: Hardware Binding with comprehensive device specs.
    Validates smart_board_id in body matches the board from the verification_token.
    Works with or without Firebase auth — the verification_token proves identity.
    """
    firebase_uid = None
    if ctx:
        board_id = ctx.board_id or ctx.user_id
        if (request.smart_board_id or "").strip().upper() != (board_id or "").strip().upper():
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Board ID in request body does not match authenticated board.",
            )
        firebase_uid = ctx.uid
    else:
        board_id = request.smart_board_id

    return await AccountableDeviceService.complete_registration(
        board_id=board_id,
        hardware_id=request.hardware_id,
        verification_token=request.verification_token,
        metadata=request.metadata,
        firebase_uid=firebase_uid,
    )


@router.post("/heartbeat")
async def device_heartbeat(
    request: DeviceHeartbeatRequest, ctx: AuthContext = Depends(authorize())
):
    """Phase 4: Operational Maintenance (Heartbeats)."""
    board_id = ctx.user_id
    return await AccountableDeviceService.record_heartbeat(board_id=board_id, heartbeat=request)
