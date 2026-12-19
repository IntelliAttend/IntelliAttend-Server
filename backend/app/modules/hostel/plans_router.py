"""Hostel joining plan endpoints.

Mounted under the existing /api/v1/hostel router so the module gate and
Firebase auth dependency are inherited unchanged.
"""

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status

from app.core.tenancy.capabilities import Capability
from app.modules.access.dependencies import ContextualAccess, require_capability
from app.modules.hostel import schemas
from app.modules.hostel.plans_service import HostelPlanService

router = APIRouter(prefix="/plans", tags=["Hostel: Joining Plans"])

_ERROR_STATUS: dict[str, int] = {
    "HOSTEL_SCOPE_DENIED": status.HTTP_403_FORBIDDEN,
    "HOSTEL_REQUIRED": status.HTTP_400_BAD_REQUEST,
    "HOSTEL_NOT_FOUND": status.HTTP_404_NOT_FOUND,
    "HOSTEL_ITEM_NOT_FOUND": status.HTTP_404_NOT_FOUND,
    "HOSTEL_PLAN_NOT_FOUND": status.HTTP_404_NOT_FOUND,
    "HOSTEL_PLAN_ITEM_NOT_FOUND": status.HTTP_404_NOT_FOUND,
    "HOSTEL_ITEM_IN_USE": status.HTTP_409_CONFLICT,
    "HOSTEL_ITEM_CODE_EXISTS": status.HTTP_409_CONFLICT,
    "HOSTEL_PLAN_CODE_EXISTS": status.HTTP_409_CONFLICT,
    "HOSTEL_PLAN_HAS_PURCHASES": status.HTTP_409_CONFLICT,
    "HOSTEL_PLAN_HAS_NO_ITEMS": status.HTTP_409_CONFLICT,
    "HOSTEL_PLAN_INACTIVE": status.HTTP_409_CONFLICT,
    "HOSTEL_PLAN_SCOPE_MISMATCH": status.HTTP_400_BAD_REQUEST,
    "HOSTEL_ITEM_SCOPE_MISMATCH": status.HTTP_400_BAD_REQUEST,
    "HOSTEL_PLAN_IMAGE_TOO_LARGE": status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
    "DUPLICATE_PLAN_PURCHASE": status.HTTP_409_CONFLICT,
    "ALLOCATION_NOT_FOUND": status.HTTP_404_NOT_FOUND,
}

_ALLOWED_IMAGE_TYPES = {"image/png", "image/jpeg", "image/webp", "image/gif"}


def _fail(error: ValueError) -> None:
    code = str(error)
    if code.startswith("INSUFFICIENT_STOCK:"):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail={"error_code": code})
    raise HTTPException(
        status_code=_ERROR_STATUS.get(code, status.HTTP_400_BAD_REQUEST),
        detail={"error_code": code},
    )


def _tenant(access: ContextualAccess) -> str:
    return access.tenant_id


# ── Reports (declared first to avoid /{plan_id} capture) ──────────────────


@router.get("/reports/overview", response_model=schemas.HostelPlanReportResponse)
async def plan_report(
    hostel_id: str | None = None,
    access: ContextualAccess = Depends(require_capability(Capability.HOSTEL_PLAN_REPORT_VIEW)),
):
    return await HostelPlanService.plan_report(_tenant(access), access.hostel_id, hostel_id)


@router.get("/reports/inventory", response_model=schemas.HostelPlanInventoryReportResponse)
async def inventory_report(
    hostel_id: str | None = None,
    access: ContextualAccess = Depends(require_capability(Capability.HOSTEL_PLAN_REPORT_VIEW)),
):
    return await HostelPlanService.inventory_report(_tenant(access), access.hostel_id, hostel_id)


@router.get("/reports/purchases", response_model=schemas.HostelPlanPurchaseReportResponse)
async def purchase_report(
    hostel_id: str | None = None,
    access: ContextualAccess = Depends(require_capability(Capability.HOSTEL_PLAN_REPORT_VIEW)),
):
    purchases = await HostelPlanService.list_purchases(_tenant(access), access.hostel_id, hostel_id)
    return {"purchases": purchases}


# ── Items ─────────────────────────────────────────────────────────────────


@router.get("/items", response_model=list[schemas.HostelItemResponse])
async def list_items(
    hostel_id: str | None = None,
    access: ContextualAccess = Depends(require_capability(Capability.HOSTEL_PLAN_VIEW)),
):
    return await HostelPlanService.list_items(_tenant(access), access.hostel_id, hostel_id)


@router.post("/items", status_code=status.HTTP_201_CREATED, response_model=schemas.HostelItemResponse)
async def create_item(
    body: schemas.HostelItemCreate,
    access: ContextualAccess = Depends(require_capability(Capability.HOSTEL_PLAN_MANAGE)),
):
    try:
        return await HostelPlanService.create_item(_tenant(access), access.hostel_id, body.model_dump())
    except ValueError as exc:
        _fail(exc)


@router.put("/items/{item_id}", response_model=schemas.HostelItemResponse)
async def update_item(
    item_id: str,
    body: schemas.HostelItemUpdate,
    access: ContextualAccess = Depends(require_capability(Capability.HOSTEL_PLAN_MANAGE)),
):
    try:
        return await HostelPlanService.update_item(
            _tenant(access), access.hostel_id, item_id, body.model_dump(exclude_none=True)
        )
    except ValueError as exc:
        _fail(exc)


@router.delete("/items/{item_id}")
async def delete_item(
    item_id: str,
    access: ContextualAccess = Depends(require_capability(Capability.HOSTEL_PLAN_MANAGE)),
):
    try:
        await HostelPlanService.delete_item(_tenant(access), access.hostel_id, item_id)
    except ValueError as exc:
        _fail(exc)
    return {"success": True}


# ── Inventory ─────────────────────────────────────────────────────────────


@router.get("/inventory", response_model=list[schemas.HostelInventoryResponse])
async def list_inventory(
    hostel_id: str | None = None,
    access: ContextualAccess = Depends(require_capability(Capability.HOSTEL_PLAN_VIEW)),
):
    return await HostelPlanService.list_inventory(_tenant(access), access.hostel_id, hostel_id)


@router.post("/inventory", response_model=schemas.HostelInventoryResponse)
async def upsert_inventory(
    body: schemas.HostelInventoryUpsert,
    access: ContextualAccess = Depends(require_capability(Capability.HOSTEL_PLAN_MANAGE)),
):
    try:
        return await HostelPlanService.upsert_inventory(_tenant(access), access.hostel_id, body.model_dump())
    except ValueError as exc:
        _fail(exc)


# ── Purchases ─────────────────────────────────────────────────────────────


@router.get("/purchases", response_model=list[schemas.HostelPlanPurchaseResponse])
async def list_purchases(
    hostel_id: str | None = None,
    student_id: str | None = None,
    plan_id: str | None = None,
    access: ContextualAccess = Depends(require_capability(Capability.HOSTEL_PLAN_REPORT_VIEW)),
):
    return await HostelPlanService.list_purchases(
        _tenant(access), access.hostel_id, hostel_id, student_id, plan_id
    )


@router.post("/purchases", status_code=status.HTTP_201_CREATED, response_model=schemas.HostelPlanPurchaseResponse)
async def purchase_plan(
    body: schemas.HostelPlanPurchaseRequest,
    access: ContextualAccess = Depends(require_capability(Capability.HOSTEL_PLAN_PURCHASE)),
):
    try:
        return await HostelPlanService.purchase(_tenant(access), access.hostel_id, body.model_dump())
    except ValueError as exc:
        _fail(exc)


# ── Plans ─────────────────────────────────────────────────────────────────


@router.get("", response_model=list[schemas.HostelPlanResponse])
async def list_plans(
    hostel_id: str | None = None,
    access: ContextualAccess = Depends(require_capability(Capability.HOSTEL_PLAN_VIEW)),
):
    return await HostelPlanService.list_plans(_tenant(access), access.hostel_id, hostel_id)


@router.post("", status_code=status.HTTP_201_CREATED, response_model=schemas.HostelPlanResponse)
async def create_plan(
    body: schemas.HostelPlanCreate,
    access: ContextualAccess = Depends(require_capability(Capability.HOSTEL_PLAN_MANAGE)),
):
    try:
        return await HostelPlanService.create_plan(_tenant(access), access.hostel_id, body.model_dump())
    except ValueError as exc:
        _fail(exc)


@router.get("/{plan_id}", response_model=schemas.HostelPlanResponse)
async def get_plan(
    plan_id: str,
    access: ContextualAccess = Depends(require_capability(Capability.HOSTEL_PLAN_VIEW)),
):
    plans = await HostelPlanService.list_plans(_tenant(access), access.hostel_id)
    match = next((plan for plan in plans if plan["id"] == plan_id), None)
    if match is None:
        _fail(ValueError("HOSTEL_PLAN_NOT_FOUND"))
    return match


@router.put("/{plan_id}", response_model=schemas.HostelPlanResponse)
async def update_plan(
    plan_id: str,
    body: schemas.HostelPlanUpdate,
    access: ContextualAccess = Depends(require_capability(Capability.HOSTEL_PLAN_MANAGE)),
):
    try:
        return await HostelPlanService.update_plan(
            _tenant(access), access.hostel_id, plan_id, body.model_dump(exclude_none=True)
        )
    except ValueError as exc:
        _fail(exc)


@router.delete("/{plan_id}")
async def delete_plan(
    plan_id: str,
    access: ContextualAccess = Depends(require_capability(Capability.HOSTEL_PLAN_MANAGE)),
):
    try:
        await HostelPlanService.delete_plan(_tenant(access), access.hostel_id, plan_id)
    except ValueError as exc:
        _fail(exc)
    return {"success": True}


@router.put("/{plan_id}/image", response_model=schemas.HostelPlanResponse)
async def upload_plan_image(
    plan_id: str,
    file: UploadFile = File(...),
    access: ContextualAccess = Depends(require_capability(Capability.HOSTEL_PLAN_MANAGE)),
):
    if file.content_type not in _ALLOWED_IMAGE_TYPES:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"error_code": "INVALID_IMAGE_TYPE"})
    content = await file.read()
    try:
        return await HostelPlanService.set_plan_image(
            _tenant(access), access.hostel_id, plan_id, content, file.content_type
        )
    except ValueError as exc:
        _fail(exc)


@router.post("/{plan_id}/items", response_model=schemas.HostelPlanResponse)
async def add_plan_item(
    plan_id: str,
    body: schemas.HostelPlanItemCreate,
    access: ContextualAccess = Depends(require_capability(Capability.HOSTEL_PLAN_MANAGE)),
):
    try:
        return await HostelPlanService.add_plan_item(
            _tenant(access), access.hostel_id, plan_id, body.model_dump()
        )
    except ValueError as exc:
        _fail(exc)


@router.put("/{plan_id}/items/{item_id}", response_model=schemas.HostelPlanResponse)
async def update_plan_item(
    plan_id: str,
    item_id: str,
    body: schemas.HostelPlanItemUpdate,
    access: ContextualAccess = Depends(require_capability(Capability.HOSTEL_PLAN_MANAGE)),
):
    # Reuse add with a replacement quantity; the unique constraint keeps one row.
    try:
        return await HostelPlanService.add_plan_item(
            _tenant(access),
            access.hostel_id,
            plan_id,
            {"item_id": item_id, "quantity": body.quantity},
        )
    except ValueError as exc:
        _fail(exc)


@router.delete("/{plan_id}/items/{item_id}", response_model=schemas.HostelPlanResponse)
async def remove_plan_item(
    plan_id: str,
    item_id: str,
    access: ContextualAccess = Depends(require_capability(Capability.HOSTEL_PLAN_MANAGE)),
):
    try:
        return await HostelPlanService.remove_plan_item(_tenant(access), access.hostel_id, plan_id, item_id)
    except ValueError as exc:
        _fail(exc)
