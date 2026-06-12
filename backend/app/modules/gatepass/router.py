from fastapi import APIRouter, Depends, status

from app.core.config import settings
from app.core.constants import UserRole
from app.core.security import get_current_user, role_checker
from app.modules.gatepass.schemas import (
    GatePassCreate,
    GatePassResponse,
    ManualExitRequest,
    PerimeterLookupResponse,
    PublicKeyResponse,
    ScanRequest,
    SyncOfflineLogs,
)
from app.modules.gatepass.service import GatePassService
from app.schemas.auth_schema import UserProfile

router = APIRouter()
gate_pass_service = GatePassService()

# --- Gate Pass Issuance (HOD) ---


@router.post(
    "/gatepass/issue",
    response_model=GatePassResponse,
    dependencies=[Depends(role_checker([UserRole.HOD, UserRole.ADMIN, UserRole.SUPER_ADMIN]))],
)
async def issue_gate_pass(
    request: GatePassCreate, current_user: UserProfile = Depends(get_current_user)
):
    """Issue a gate pass for a student (HOD only)."""
    return await gate_pass_service.issue_gate_pass(
        hod_id=current_user.id,
        student_roll_number=request.student_roll_number,
        ttl_minutes=request.ttl_minutes,
    )


# --- Perimeter Management (Watchman) ---


@router.get("/perimeter/public-key", response_model=PublicKeyResponse)
async def get_public_key():
    """Fetch Public Key for offline JWT verification."""
    # Since we use symmetric key for JWT_SECRET in this MVP,
    # normally we'd return a real public key if using RS256.
    # For HS256, we might return the secret (SECURITY RISK!) or use RS256.
    # The requirement says "Fetch Public Key", implying asymmetric.
    # If the system is HS256, we'll return a placeholder or the secret if explicitly requested.
    # Security: Never expose JWT_SECRET. Return a placeholder for HS256; use RS256 in production.
    return {"public_key": "HS256 in use — asymmetric (RS256) public key not available"}  # Security fix


@router.post(
    "/perimeter/scan",
    dependencies=[Depends(role_checker([UserRole.WATCHMAN, UserRole.ADMIN, UserRole.SUPER_ADMIN]))],
)
async def scan_token(request: ScanRequest):
    """Verify and consume a scanned JWT (Online)."""
    return await gate_pass_service.verify_and_consume_token(
        watchman_id=request.watchman_id, gate_id=request.gate_id, scanned_jwt=request.scanned_jwt
    )


@router.post(
    "/perimeter/sync-offline-audits",
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(role_checker([UserRole.WATCHMAN, UserRole.ADMIN, UserRole.SUPER_ADMIN]))],
)
async def sync_offline_audits(
    request: SyncOfflineLogs, current_user: UserProfile = Depends(get_current_user)
):
    """Accept batch of offline exit logs."""
    return await gate_pass_service.sync_offline_audits(
        watchman_id=current_user.id, logs=[log.model_dump() for log in request.logs]
    )


@router.get(
    "/perimeter/lookup/{roll_number}",
    response_model=PerimeterLookupResponse,
    dependencies=[Depends(role_checker([UserRole.WATCHMAN, UserRole.ADMIN, UserRole.SUPER_ADMIN]))],
)
async def lookup_student(roll_number: str):
    """Manual roll number lookup for dead phone protocol."""
    return await gate_pass_service.lookup_student_pass(roll_number)


@router.post(
    "/perimeter/manual-exit",
    dependencies=[Depends(role_checker([UserRole.WATCHMAN, UserRole.ADMIN, UserRole.SUPER_ADMIN]))],
)
async def manual_exit(request: ManualExitRequest):
    """Manually execute exit for a student."""
    return await gate_pass_service.manual_exit(
        watchman_id=request.watchman_id,
        gate_id=request.gate_id,
        roll_number=request.student_roll_number,
    )
