import logging

from fastapi import APIRouter, Depends, HTTPException, status

from app.core.authorization import AuthContext, authorize
from app.core.rbac.permissions import Permission
from app.modules.leaves import schemas
from app.modules.leaves.service import LeaveService

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Faculty: Leaves"])


@router.get("/leaves/mine")
async def my_leaves(
    ctx: AuthContext = Depends(authorize()),
):
    """Own leave requests plus computed yearly balances."""
    return await LeaveService.list_mine(ctx.user_id)


@router.post("/leaves", status_code=status.HTTP_201_CREATED)
async def apply_leave(
    body: schemas.LeaveApplyRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.LEAVE_VIEW])),
):
    try:
        return await LeaveService.apply(
            faculty_id=ctx.user_id,
            institution_id=getattr(ctx, "institution_id", None),
            leave_type=body.leave_type,
            from_date=body.from_date,
            to_date=body.to_date,
            reason=body.reason,
            substitute_faculty_id=body.substitute_faculty_id,
            attachment_ids=body.attachment_ids,
        )
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(e))


@router.post("/leaves/{request_id}/cancel")
async def cancel_leave(
    request_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.LEAVE_VIEW])),
):
    try:
        await LeaveService.cancel(ctx.user_id, request_id)
        return {"message": "Leave request cancelled"}
    except LookupError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
