import logging

from fastapi import APIRouter, Depends, HTTPException, status

from app.core.rbac.dependencies import require_infra_mode
from app.schemas.auth_schema import UserProfile
from app.schemas.infrastructure_schema import FingerprintSubmission, RoomCreate
from app.services.infrastructure_service import InfrastructureService

logger = logging.getLogger(__name__)

router = APIRouter()


@router.post("/rooms/provision/{tenant_id}", status_code=status.HTTP_201_CREATED)
async def provision_room_infra(
    tenant_id: str,
    room_data: RoomCreate,
    user: UserProfile = Depends(require_infra_mode),  # Requires Header + Permission
):
    """
    [INFRA MODE] Provision a physical room with trusted anchors.
    This locks the room immediately.
    """
    try:
        room_id = await InfrastructureService.provision_room(
            tenant_id, room_data, actor_id=user.user_id
        )
        return {"success": True, "room_id": room_id, "message": "Room provisioned and LOCKED."}
    except ValueError as e:
        raise HTTPException(status_code=409, detail=e.args[0] if e.args else "Conflict.")
    except Exception as e:
        logger.error("provision_room_infra failed: %s", str(e)[:200])
        raise HTTPException(status_code=500, detail="Failed to provision room.")


@router.post("/calibration/calculate")
async def calculate_anchors(
    submission: FingerprintSubmission, user: UserProfile = Depends(require_infra_mode)
):
    """
    [INFRA MODE] specific helper to calculate averages from a 'Walk' inside a room.
    Does not save data, just returns suggested anchors.
    """
    return await InfrastructureService.calibrate_from_fingerprint(submission)
