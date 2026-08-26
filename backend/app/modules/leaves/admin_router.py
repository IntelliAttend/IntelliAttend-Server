import logging

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.core.rbac.clearance import ClearanceContext, verify_clearance_axis
from app.modules.leaves.schemas import LeaveReviewRequest
from app.modules.leaves.service import LeaveService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/v2/admin/leaves", tags=["Admin: Leaves"])


@router.get("")
async def list_leave_requests(
    status_filter: str | None = Query(None, alias="status"),
    ctx: ClearanceContext = Depends(
        verify_clearance_axis(
            required_axis=["academic"],
            required_scopes=["leaves:review"],
            min_clearance=1,
        )
    ),
):
    return await LeaveService.admin_list(status_filter)


@router.patch("/{request_id}/review")
async def review_leave_request(
    request_id: str,
    body: LeaveReviewRequest,
    ctx: ClearanceContext = Depends(
        verify_clearance_axis(
            required_axis=["academic"],
            required_scopes=["leaves:review"],
            min_clearance=2,
        )
    ),
):
    try:
        return await LeaveService.review(ctx.uid, request_id, body.action)
    except LookupError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
