from fastapi import APIRouter, Depends, HTTPException

from app.core.authorization import AuthContext, authorize
from app.services.academic.period_grid_service import PeriodGridService

router = APIRouter(prefix="/v2/admin/period-grids", tags=["V2 Admin: Period Grids"])


@router.get("")
async def list_grids(ctx: AuthContext = Depends(authorize())):
    if not ctx.institution_id:
        raise HTTPException(status_code=403, detail="No institution context")
    return await PeriodGridService.list_grids(ctx.institution_id)


@router.post("", status_code=201)
async def create_grid(body: dict, ctx: AuthContext = Depends(authorize())):
    if not ctx.institution_id:
        raise HTTPException(status_code=403, detail="No institution context")
    try:
        gid = await PeriodGridService.create_grid(
            institution_id=ctx.institution_id,
            code=body["code"],
            name=body["name"],
            scope_type=body.get("scope_type", "institution"),
            scope_id=body.get("scope_id"),
            is_default=body.get("is_default", False),
            periods=body.get("periods"),
        )
        return {"id": gid}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.put("/{grid_id}/periods")
async def update_periods(grid_id: str, body: dict, ctx: AuthContext = Depends(authorize())):
    try:
        await PeriodGridService.update_periods(grid_id, body.get("periods", []))
        return {"message": "updated"}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
