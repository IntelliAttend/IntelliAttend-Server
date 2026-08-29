import logging

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.core.authorization import AuthContext, authorize
from app.core.rbac.permissions import Permission
from app.modules.leaves.schemas import LeaveReviewRequest
from app.modules.leaves.service import LeaveService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/v2/admin/leaves", tags=["Admin: Leaves"])


@router.get("")
async def list_leave_requests(
    status_filter: str | None = Query(None, alias="status"),
    applicant_type: str | None = Query(None, alias="applicant_type"),
    ctx: AuthContext = Depends(authorize()),
):
    return await LeaveService.admin_list(status_filter, applicant_type)


@router.patch("/{request_id}/review")
async def review_leave_request(
    request_id: str,
    body: LeaveReviewRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.LEAVE_APPROVE])),
):
    try:
        return await LeaveService.review(ctx.user_id, request_id, body.action)
    except LookupError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
