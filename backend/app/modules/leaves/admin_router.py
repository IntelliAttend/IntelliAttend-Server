import logging

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from app.core.authorization import AuthContext, authorize
from app.core.database import get_session_factory
from app.core.rbac.permissions import Permission
from app.core.tenancy.scoped import request_scope, scoped_user_ids
from app.modules.leaves.schemas import LeaveReviewRequest
from app.modules.leaves.service import LeaveService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/v2/admin/leaves", tags=["Admin: Leaves"])


@router.get("")
async def list_leave_requests(
    request: Request,
    status_filter: str | None = Query(None, alias="status"),
    applicant_type: str | None = Query(None, alias="applicant_type"),
    ctx: AuthContext = Depends(authorize()),
):
    from app.core.tenancy.context import get_required_tenant

    user_ids = None
    tctx = get_required_tenant()
    if tctx is not None and tctx.tenant_id:
        factory = get_session_factory()
        async with factory() as session:
            resource_ids = await request_scope(session, request, ctx)
            user_ids = await scoped_user_ids(session, tctx.tenant_id, resource_ids)
    return await LeaveService.admin_list(status_filter, applicant_type, user_ids=user_ids)


@router.patch("/{request_id}/review")
async def review_leave_request(
    request_id: str,
    body: LeaveReviewRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.LEAVE_APPROVE])),
):
    try:
        return await LeaveService.review(ctx.user_id, request_id, body.action, body.comment)
    except LookupError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
