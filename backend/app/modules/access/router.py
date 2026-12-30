from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.core.authorization import AuthContext, authorize
from app.core.rbac.permissions import Permission
from app.modules.access import schemas
from app.modules.access.dependencies import LEGACY_PERSONA
from app.modules.access.service import AccessService

router = APIRouter(prefix="/api/v1/access", tags=["Contextual Access"])


def _tenant(ctx: AuthContext) -> str:
    if not ctx.institution_id:
        raise HTTPException(status_code=403, detail={"error_code": "TENANT_REQUIRED"})
    return ctx.institution_id


@router.get("/users", response_model=list[schemas.AssignableUser])
async def list_assignable_users(
    search: str | None = Query(default=None, alias="q"),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.USER_VIEW])),
):
    return await AccessService.list_assignable_users(_tenant(ctx), search)


@router.get("/hostels", response_model=list[schemas.ScopeOption])
async def list_hostels(
    ctx: AuthContext = Depends(authorize(permissions=[Permission.USER_VIEW])),
):
    return await AccessService.list_hostels(_tenant(ctx))


@router.get("/stock-locations", response_model=list[schemas.ScopeOption])
async def list_stock_locations(
    ctx: AuthContext = Depends(authorize(permissions=[Permission.USER_VIEW])),
):
    return await AccessService.list_stock_locations(_tenant(ctx))


@router.get("/role-assignments", response_model=list[schemas.RoleAssignmentResponse])
async def list_role_assignments(
    ctx: AuthContext = Depends(authorize(permissions=[Permission.USER_VIEW])),
):
    return await AccessService.list_assignments(_tenant(ctx))


@router.post("/role-assignments", status_code=status.HTTP_201_CREATED)
async def create_role_assignment(
    body: schemas.CreateRoleAssignmentRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.USER_UPDATE])),
):
    try:
        result = await AccessService.create_assignment(
            _tenant(ctx), body.model_dump(), granted_by=ctx.user_id
        )
        return {"success": True, **result}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.put("/role-assignments/{assignment_id}")
async def update_role_assignment(
    assignment_id: str,
    body: schemas.UpdateRoleAssignmentRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.USER_UPDATE])),
):
    try:
        result = await AccessService.update_assignment(
            _tenant(ctx), assignment_id, body.model_dump(exclude_none=True)
        )
        return {"success": True, **result}
    except ValueError as exc:
        code = 404 if str(exc) == "ASSIGNMENT_NOT_FOUND" else 400
        raise HTTPException(status_code=code, detail=str(exc)) from exc


@router.delete("/role-assignments/{assignment_id}")
async def deactivate_role_assignment(
    assignment_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.USER_UPDATE])),
):
    try:
        await AccessService.deactivate_assignment(_tenant(ctx), assignment_id)
        return {"success": True, "message": "Role assignment deactivated"}
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/staff-credentials", status_code=status.HTTP_201_CREATED, response_model=schemas.ProvisionStaffResponse)
async def provision_staff_credentials(
    body: schemas.ProvisionStaffRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.USER_UPDATE])),
):
    try:
        return await AccessService.provision_staff_credentials(
            _tenant(ctx), body.model_dump(), actor_id=ctx.user_id
        )
    except ValueError as exc:
        code = status.HTTP_409_CONFLICT if str(exc) == "EMAIL_EXISTS" else status.HTTP_400_BAD_REQUEST
        raise HTTPException(status_code=code, detail=str(exc)) from exc


@router.get("/users/{user_id}/campuses", response_model=list[str])
async def get_user_campuses(
    user_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.USER_VIEW])),
):
    return await AccessService.list_user_campuses(_tenant(ctx), user_id)


@router.put("/users/{user_id}/campuses")
async def set_user_campuses(
    user_id: str,
    body: schemas.UserCampusesRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.USER_UPDATE])),
):
    try:
        campus_ids = await AccessService.set_user_campuses(
            _tenant(ctx), user_id, body.campus_ids, actor_id=ctx.user_id
        )
    except ValueError as exc:
        code = 404 if str(exc) == "USER_NOT_FOUND" else 400
        raise HTTPException(status_code=code, detail=str(exc)) from exc
    return {"user_id": user_id, "campus_ids": campus_ids}


@router.get("/me", response_model=schemas.MyAccessResponse)
async def my_access(ctx: AuthContext = Depends(authorize())):
    # Keep the legacy projection during rollout: users without a contextual
    # assignment must still see the capabilities their old role implies.
    return await AccessService.my_access(
        _tenant(ctx),
        ctx.user_id,
        fallback_persona=LEGACY_PERSONA.get(ctx.role, ctx.role),
    )
