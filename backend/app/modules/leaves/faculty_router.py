import logging

from fastapi import APIRouter, Depends, HTTPException, status

from app.core.security import role_checker
from app.modules.leaves import schemas
from app.modules.leaves.service import LeaveService
from app.schemas.auth_schema import UserProfile

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Faculty: Leaves"])


@router.get("/leaves/mine")
async def my_leaves(
    current_user: UserProfile = Depends(role_checker(["faculty", "admin", "super_admin"])),
):
    """Own leave requests plus computed yearly balances."""
    return await LeaveService.list_mine(current_user.id)


@router.post("/leaves", status_code=status.HTTP_201_CREATED)
async def apply_leave(
    body: schemas.LeaveApplyRequest,
    current_user: UserProfile = Depends(role_checker(["faculty", "admin", "super_admin"])),
):
    try:
        return await LeaveService.apply(
            faculty_id=current_user.id,
            institution_id=getattr(current_user, "institution_id", None),
            leave_type=body.leave_type,
            from_date=body.from_date,
            to_date=body.to_date,
            reason=body.reason,
            substitute_faculty_id=body.substitute_faculty_id,
        )
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(e))


@router.post("/leaves/{request_id}/cancel")
async def cancel_leave(
    request_id: str,
    current_user: UserProfile = Depends(role_checker(["faculty", "admin", "super_admin"])),
):
    try:
        await LeaveService.cancel(current_user.id, request_id)
        return {"message": "Leave request cancelled"}
    except LookupError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
