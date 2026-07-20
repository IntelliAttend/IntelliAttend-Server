import logging
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.core.security import role_checker
from app.schemas.auth_schema import UserProfile
from app.schemas.board_config_schema import (
    BoardConfigSetFlagsRequest,
    BoardConfigForceUpdateRequest,
    BoardVersionInfo,
)
from app.services.board.board_config_service import BoardConfigService

logger = logging.getLogger(__name__)
router = APIRouter()


@router.post("/board/{board_id}/deregister")
async def deregister_board(
    board_id: str,
    current_user: UserProfile = Depends(role_checker(["admin", "super_admin"])),
):
    """
    Deregister a SmartBoard — sets auth_status → pending and clears firebase_uid.
    On next heartbeat the board will receive a 401 and enter offline mode.
    The board must re-register to obtain a new Firebase UID.
    """
    from app.repositories.user_repository import UserRepository
    from app.services.board.board_notification_service import BoardNotificationService

    repo = UserRepository()
    user = await repo.get_by_id(board_id)

    if not user:
        raise HTTPException(status_code=404, detail="Board not found")

    if user.role != "board":
        raise HTTPException(
            status_code=400,
            detail=f"User {board_id} has role '{user.role}', not 'board'",
        )

    if user.auth_status == "pending":
        raise HTTPException(
            status_code=404,
            detail="Board is already in pending state",
        )

    await repo.update_user(
        board_id,
        {
            "auth_status": "pending",
            "firebase_uid": None,
        },
    )

    try:
        await BoardNotificationService.send_system_alert(
            smart_board_id=board_id,
            title="Board Deregistered",
            body=(
                "This SmartBoard has been deregistered by an administrator. "
                "Please contact support to re-register."
            ),
        )
    except Exception as e:
        logger.warning("Failed to send deregister notification to board=%s: %s", board_id, e)

    logger.info("Board %s deregistered by admin %s", board_id, current_user.id)

    return {
        "status": "ok",
        "board_id": board_id,
        "deregistered": True,
    }


@router.post("/config/flags")
async def set_board_flags(
    body: BoardConfigSetFlagsRequest,
    current_user: UserProfile = Depends(role_checker(["admin", "super_admin"])),
):
    if body.board_ids:
        for bid in body.board_ids:
            await BoardConfigService.set_flags(
                institution_id=body.institution_id,
                board_id=bid,
                flags=body.flags,
            )
    else:
        await BoardConfigService.set_flags(
            institution_id=body.institution_id,
            flags=body.flags,
        )

    return {"status": "ok", "applied_to": body.board_ids or f"institution:{body.institution_id}"}


@router.post("/config/force-update")
async def set_board_force_update(
    body: BoardConfigForceUpdateRequest,
    current_user: UserProfile = Depends(role_checker(["admin", "super_admin"])),
):
    update_data = body.update.model_dump(exclude_none=True) if body.update else {}

    if body.board_ids:
        for bid in body.board_ids:
            await BoardConfigService.set_force_update(
                institution_id=body.institution_id,
                board_id=bid,
                update=update_data,
            )
    else:
        await BoardConfigService.set_force_update(
            institution_id=body.institution_id,
            update=update_data,
        )

    return {"status": "ok", "applied_to": body.board_ids or f"institution:{body.institution_id}"}


@router.get("/boards/versions", response_model=list[BoardVersionInfo])
async def get_board_versions(
    current_user: UserProfile = Depends(role_checker(["admin", "super_admin"])),
):
    return await BoardConfigService.get_version_distribution()
