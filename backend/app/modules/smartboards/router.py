import logging

from fastapi import APIRouter, Depends, HTTPException, status

from app.core.rbac.clearance import ClearanceContext, verify_clearance_axis
from app.modules.smartboards.schemas import SmartBoardNotifyRequest, SmartBoardResponse
from app.services.admin.board_admin_service import BoardAdminService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/v2/admin/smartboards", tags=["Admin: SmartBoards"])


@router.get("", response_model=list[SmartBoardResponse])
async def list_smartboards(
    building: str | None = None,
    ctx: ClearanceContext = Depends(verify_clearance_axis(
        required_axis=["infra", "academic"],
        required_scopes=["smartboards:read"],
        min_clearance=1,
    )),
):
    boards = await BoardAdminService.list_boards()
    if building:
        boards = [b for b in boards if b.get("building") == building]
    return boards


@router.get("/{board_id}", response_model=SmartBoardResponse)
async def get_smartboard(
    board_id: str,
    ctx: ClearanceContext = Depends(verify_clearance_axis(
        required_axis=["infra", "academic"],
        required_scopes=["smartboards:read"],
        min_clearance=1,
    )),
):
    board = await BoardAdminService.get_board(board_id)
    if not board:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="SmartBoard not found")
    return board


@router.post("/notify")
async def notify_smartboards(
    body: SmartBoardNotifyRequest,
    ctx: ClearanceContext = Depends(verify_clearance_axis(
        required_axis=["infra", "academic"],
        required_scopes=["smartboards:write"],
        min_clearance=2,
    )),
):
    from app.schemas.board_notification_schema import BoardNotificationCreate
    from app.services.board.board_notification_service import BoardNotificationService

    boards = await BoardAdminService.list_boards()

    if body.target_type == "all":
        target_ids = [b["board_id"] for b in boards if b.get("is_active") is not False]
    elif body.target_type == "building":
        target_ids = [
            b["board_id"] for b in boards
            if b.get("building") == body.target_value and b.get("is_active") is not False
        ]
    elif body.target_type == "board_ids":
        if not body.target_value or not isinstance(body.target_value, list):
            raise HTTPException(status_code=400, detail="target_value must be a list of board_ids for board_ids target type")
        target_ids = body.target_value
    else:
        raise HTTPException(status_code=400, detail=f"Unknown target_type: {body.target_type}")

    if not target_ids:
        raise HTTPException(status_code=404, detail="No SmartBoards match the given target")

    sent_ids = []
    for bid in target_ids:
        try:
            nid = await BoardNotificationService.send_notification(
                BoardNotificationCreate(
                    smart_board_id=bid,
                    title=body.title,
                    body=body.body,
                    type=body.type,
                    duration_seconds=body.duration_seconds,
                )
            )
            sent_ids.append(nid)
        except Exception as e:
            logger.warning("Failed to notify board=%s: %s", bid, str(e)[:150])

    return {
        "success": True,
        "targeted_count": len(target_ids),
        "sent_count": len(sent_ids),
        "notification_ids": sent_ids,
    }
