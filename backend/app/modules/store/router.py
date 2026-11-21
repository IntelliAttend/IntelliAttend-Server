from fastapi import APIRouter, Depends, HTTPException, status

from app.core.tenancy.capabilities import Capability
from app.modules.access.dependencies import ContextualAccess, require_capability
from app.modules.store import schemas
from app.modules.store.service import StoreService

router = APIRouter(prefix="/api/v1/store", tags=["Store: Inventory"])

_ERROR_STATUS: dict[str, int] = {
    "LOCATION_SCOPE_DENIED": status.HTTP_403_FORBIDDEN,
    "CAPABILITY_REQUIRED": status.HTTP_403_FORBIDDEN,
    "LOCATION_NOT_FOUND": status.HTTP_404_NOT_FOUND,
    "CATEGORY_NOT_FOUND": status.HTTP_404_NOT_FOUND,
    "SUBCATEGORY_NOT_FOUND": status.HTTP_404_NOT_FOUND,
    "UNIT_NOT_FOUND": status.HTTP_404_NOT_FOUND,
    "SUPPLIER_NOT_FOUND": status.HTTP_404_NOT_FOUND,
    "ITEM_NOT_FOUND": status.HTTP_404_NOT_FOUND,
    "BATCH_NOT_FOUND": status.HTTP_404_NOT_FOUND,
    "PURCHASE_NOT_FOUND": status.HTTP_404_NOT_FOUND,
    "PURCHASE_ITEM_NOT_FOUND": status.HTTP_404_NOT_FOUND,
    "SALE_NOT_FOUND": status.HTTP_404_NOT_FOUND,
    "SALE_ITEM_NOT_FOUND": status.HTTP_404_NOT_FOUND,
    "INDENT_NOT_FOUND": status.HTTP_404_NOT_FOUND,
    "CATEGORY_CODE_EXISTS": status.HTTP_409_CONFLICT,
    "SUBCATEGORY_CODE_EXISTS": status.HTTP_409_CONFLICT,
    "UNIT_CODE_EXISTS": status.HTTP_409_CONFLICT,
    "SUPPLIER_CODE_EXISTS": status.HTTP_409_CONFLICT,
    "ITEM_CODE_EXISTS": status.HTTP_409_CONFLICT,
    "CONVERSION_EXISTS": status.HTTP_409_CONFLICT,
    "BATCH_EXISTS": status.HTTP_409_CONFLICT,
    "PURCHASE_NUMBER_EXISTS": status.HTTP_409_CONFLICT,
    "SALE_NUMBER_EXISTS": status.HTTP_409_CONFLICT,
    "RETURN_NUMBER_EXISTS": status.HTTP_409_CONFLICT,
    "ADJUSTMENT_NUMBER_EXISTS": status.HTTP_409_CONFLICT,
    "INDENT_NUMBER_EXISTS": status.HTTP_409_CONFLICT,
    "MASTER_IN_USE": status.HTTP_409_CONFLICT,
    "INSUFFICIENT_STOCK": status.HTTP_409_CONFLICT,
    "RETURN_QUANTITY_EXCEEDED": status.HTTP_409_CONFLICT,
    "ADJUSTMENT_NO_CHANGE": status.HTTP_409_CONFLICT,
    "INDENT_NOT_PENDING": status.HTTP_409_CONFLICT,
    "INDENT_NOT_APPROVED": status.HTTP_409_CONFLICT,
    "APPROVED_QUANTITY_EXCEEDED": status.HTTP_409_CONFLICT,
}


def _fail(error: ValueError) -> None:
    code = str(error)
    raise HTTPException(
        status_code=_ERROR_STATUS.get(code, status.HTTP_400_BAD_REQUEST),
        detail={"error_code": code},
    )


def _tenant(access: ContextualAccess) -> str:
    return access.tenant_id


# ── Locations and masters ────────────────────────────────────────────────────


@router.get("/locations", response_model=list[schemas.LocationOption])
async def list_locations(
    access: ContextualAccess = Depends(require_capability(Capability.STORE_VIEW)),
):
    return await StoreService.list_locations(_tenant(access), access.stock_location_id)


@router.get("/masters/{kind}", response_model=list[schemas.MasterResponse])
async def list_masters(
    kind: str,
    access: ContextualAccess = Depends(require_capability(Capability.STORE_VIEW)),
):
    try:
        return await StoreService.list_master(_tenant(access), kind)
    except ValueError as exc:
        _fail(exc)


@router.post(
    "/masters/{kind}",
    status_code=status.HTTP_201_CREATED,
    response_model=schemas.MasterResponse,
)
async def create_master(
    kind: str,
    body: schemas.MasterWrite,
    access: ContextualAccess = Depends(require_capability(Capability.STORE_ITEM_MANAGE)),
):
    try:
        return await StoreService.create_master(_tenant(access), kind, body.model_dump())
    except ValueError as exc:
        _fail(exc)


@router.put("/masters/{kind}/{row_id}", response_model=schemas.MasterResponse)
async def update_master(
    kind: str,
    row_id: str,
    body: schemas.MasterWrite,
    access: ContextualAccess = Depends(require_capability(Capability.STORE_ITEM_MANAGE)),
):
    try:
        return await StoreService.update_master(
            _tenant(access), kind, row_id, body.model_dump(exclude_none=True)
        )
    except ValueError as exc:
        _fail(exc)


@router.delete("/masters/{kind}/{row_id}")
async def delete_master(
    kind: str,
    row_id: str,
    access: ContextualAccess = Depends(require_capability(Capability.STORE_ITEM_MANAGE)),
):
    try:
        await StoreService.delete_master(_tenant(access), kind, row_id)
    except ValueError as exc:
        _fail(exc)
    return {"success": True}


@router.get("/units/convert", response_model=schemas.UnitConversionResult)
async def convert_units(
    from_unit_id: str,
    to_unit_id: str,
    quantity: float,
    access: ContextualAccess = Depends(require_capability(Capability.STORE_VIEW)),
):
    try:
        return await StoreService.convert_units(
            _tenant(access), from_unit_id, to_unit_id, quantity
        )
    except ValueError as exc:
        _fail(exc)


# ── Batches and opening stock ───────────────────────────────────────────────


@router.get("/batches", response_model=list[schemas.BatchResponse])
async def list_batches(
    item_id: str | None = None,
    access: ContextualAccess = Depends(require_capability(Capability.STORE_VIEW)),
):
    return await StoreService.list_batches(_tenant(access), item_id)


@router.post(
    "/batches",
    status_code=status.HTTP_201_CREATED,
    response_model=schemas.BatchResponse,
)
async def create_batch(
    body: schemas.BatchCreate,
    access: ContextualAccess = Depends(require_capability(Capability.STORE_ITEM_MANAGE)),
):
    try:
        return await StoreService.create_batch(_tenant(access), body.model_dump())
    except ValueError as exc:
        _fail(exc)


@router.post("/opening-stock", status_code=status.HTTP_201_CREATED, response_model=dict)
async def create_opening(
    body: schemas.OpeningStockCreate,
    access: ContextualAccess = Depends(require_capability(Capability.STORE_STOCK_POST)),
):
    try:
        return await StoreService.create_opening(
            _tenant(access), access.stock_location_id, access.user_id, body.model_dump()
        )
    except ValueError as exc:
        _fail(exc)


# ── Purchases ────────────────────────────────────────────────────────────────


@router.get("/purchases", response_model=list[dict])
async def list_purchases(
    stock_location_id: str | None = None,
    supplier_id: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    access: ContextualAccess = Depends(require_capability(Capability.STORE_VIEW)),
):
    from datetime import date as _date

    return await StoreService.list_purchases(
        _tenant(access),
        access.stock_location_id,
        stock_location_id,
        supplier_id,
        _date.fromisoformat(date_from) if date_from else None,
        _date.fromisoformat(date_to) if date_to else None,
    )


@router.post("/purchases", status_code=status.HTTP_201_CREATED, response_model=dict)
async def create_purchase(
    body: schemas.PurchaseCreate,
    access: ContextualAccess = Depends(require_capability(Capability.STORE_PURCHASE_MANAGE)),
):
    try:
        return await StoreService.create_purchase(
            _tenant(access), access.stock_location_id, access.user_id, body.model_dump()
        )
    except ValueError as exc:
        _fail(exc)


@router.get("/purchases/{purchase_id}", response_model=dict)
async def get_purchase(
    purchase_id: str,
    access: ContextualAccess = Depends(require_capability(Capability.STORE_VIEW)),
):
    try:
        return await StoreService.get_purchase(
            _tenant(access), access.stock_location_id, purchase_id
        )
    except ValueError as exc:
        _fail(exc)


@router.post("/purchases/{purchase_id}/returns", status_code=status.HTTP_201_CREATED, response_model=dict)
async def create_purchase_return(
    purchase_id: str,
    body: schemas.PurchaseReturnCreate,
    access: ContextualAccess = Depends(require_capability(Capability.STORE_PURCHASE_MANAGE)),
):
    try:
        return await StoreService.create_purchase_return(
            _tenant(access),
            access.stock_location_id,
            access.user_id,
            purchase_id,
            body.model_dump(),
        )
    except ValueError as exc:
        _fail(exc)


@router.get("/purchase-returns", response_model=list[dict])
async def list_purchase_returns(
    stock_location_id: str | None = None,
    access: ContextualAccess = Depends(require_capability(Capability.STORE_VIEW)),
):
    return await StoreService.list_purchase_returns(
        _tenant(access), access.stock_location_id, stock_location_id
    )


# ── Sales / issues ───────────────────────────────────────────────────────────


@router.get("/sales", response_model=list[dict])
async def list_sales(
    stock_location_id: str | None = None,
    department: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    access: ContextualAccess = Depends(require_capability(Capability.STORE_VIEW)),
):
    from datetime import date as _date

    return await StoreService.list_sales(
        _tenant(access),
        access.stock_location_id,
        stock_location_id,
        department,
        _date.fromisoformat(date_from) if date_from else None,
        _date.fromisoformat(date_to) if date_to else None,
    )


@router.post("/sales", status_code=status.HTTP_201_CREATED, response_model=dict)
async def create_sale(
    body: schemas.SaleCreate,
    access: ContextualAccess = Depends(require_capability(Capability.STORE_STOCK_POST)),
):
    try:
        return await StoreService.create_sale(
            _tenant(access), access.stock_location_id, access.user_id, body.model_dump()
        )
    except ValueError as exc:
        _fail(exc)


@router.get("/sales/{sale_id}", response_model=dict)
async def get_sale(
    sale_id: str,
    access: ContextualAccess = Depends(require_capability(Capability.STORE_VIEW)),
):
    try:
        return await StoreService.get_sale(_tenant(access), access.stock_location_id, sale_id)
    except ValueError as exc:
        _fail(exc)


@router.post("/sales/{sale_id}/returns", status_code=status.HTTP_201_CREATED, response_model=dict)
async def create_sale_return(
    sale_id: str,
    body: schemas.SaleReturnCreate,
    access: ContextualAccess = Depends(require_capability(Capability.STORE_STOCK_POST)),
):
    try:
        return await StoreService.create_sale_return(
            _tenant(access), access.stock_location_id, access.user_id, sale_id, body.model_dump()
        )
    except ValueError as exc:
        _fail(exc)


@router.get("/sales-returns", response_model=list[dict])
async def list_sales_returns(
    stock_location_id: str | None = None,
    access: ContextualAccess = Depends(require_capability(Capability.STORE_VIEW)),
):
    return await StoreService.list_sales_returns(
        _tenant(access), access.stock_location_id, stock_location_id
    )


# ── Adjustments ──────────────────────────────────────────────────────────────


@router.get("/adjustments", response_model=list[dict])
async def list_adjustments(
    stock_location_id: str | None = None,
    access: ContextualAccess = Depends(require_capability(Capability.STORE_VIEW)),
):
    return await StoreService.list_adjustments(
        _tenant(access), access.stock_location_id, stock_location_id
    )


@router.post("/adjustments", status_code=status.HTTP_201_CREATED, response_model=dict)
async def create_adjustment(
    body: schemas.AdjustmentCreate,
    access: ContextualAccess = Depends(require_capability(Capability.STORE_STOCK_POST)),
):
    try:
        return await StoreService.create_adjustment(
            _tenant(access), access.stock_location_id, access.user_id, body.model_dump()
        )
    except ValueError as exc:
        _fail(exc)


# ── Stock views ──────────────────────────────────────────────────────────────


@router.get("/current-stock", response_model=list[schemas.CurrentStockItem])
async def current_stock(
    stock_location_id: str | None = None,
    item_id: str | None = None,
    category_id: str | None = None,
    batch_id: str | None = None,
    low_stock_only: bool = False,
    access: ContextualAccess = Depends(require_capability(Capability.STORE_VIEW)),
):
    try:
        return await StoreService.current_stock(
            _tenant(access),
            access.stock_location_id,
            stock_location_id,
            item_id,
            category_id,
            batch_id,
            low_stock_only,
        )
    except ValueError as exc:
        _fail(exc)


@router.get("/transactions", response_model=list[schemas.StockLedgerItem])
async def ledger(
    stock_location_id: str | None = None,
    item_id: str | None = None,
    batch_id: str | None = None,
    transaction_type: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    limit: int = 200,
    access: ContextualAccess = Depends(require_capability(Capability.STORE_VIEW)),
):
    from datetime import date as _date

    try:
        return await StoreService.ledger(
            _tenant(access),
            access.stock_location_id,
            stock_location_id,
            item_id,
            batch_id,
            transaction_type,
            _date.fromisoformat(date_from) if date_from else None,
            _date.fromisoformat(date_to) if date_to else None,
            limit,
        )
    except ValueError as exc:
        _fail(exc)


# ── Indents ──────────────────────────────────────────────────────────────────


@router.get("/indents", response_model=list[dict])
async def list_indents(
    stock_location_id: str | None = None,
    status: str | None = None,
    access: ContextualAccess = Depends(require_capability(Capability.STORE_VIEW)),
):
    return await StoreService.list_indents(
        _tenant(access), access.stock_location_id, stock_location_id, status
    )


@router.post("/indents", status_code=status.HTTP_201_CREATED, response_model=dict)
async def create_indent(
    body: schemas.IndentCreate,
    access: ContextualAccess = Depends(require_capability(Capability.STORE_STOCK_POST)),
):
    try:
        return await StoreService.create_indent(
            _tenant(access), access.stock_location_id, access.user_id, body.model_dump()
        )
    except ValueError as exc:
        _fail(exc)


@router.get("/indents/{indent_id}", response_model=dict)
async def get_indent(
    indent_id: str,
    access: ContextualAccess = Depends(require_capability(Capability.STORE_VIEW)),
):
    try:
        return await StoreService.get_indent(
            _tenant(access), access.stock_location_id, indent_id
        )
    except ValueError as exc:
        _fail(exc)


@router.post("/indents/{indent_id}/approve", response_model=dict)
async def approve_indent(
    indent_id: str,
    body: schemas.IndentApproveRequest | None = None,
    access: ContextualAccess = Depends(require_capability(Capability.STORE_INDENT_APPROVE)),
):
    try:
        return await StoreService.approve_indent(
            _tenant(access),
            access.stock_location_id,
            access.user_id,
            indent_id,
            body.model_dump() if body else {},
        )
    except ValueError as exc:
        _fail(exc)


@router.post("/indents/{indent_id}/reject", response_model=dict)
async def reject_indent(
    indent_id: str,
    body: schemas.IndentRejectRequest | None = None,
    access: ContextualAccess = Depends(require_capability(Capability.STORE_INDENT_APPROVE)),
):
    try:
        return await StoreService.reject_indent(
            _tenant(access),
            access.stock_location_id,
            indent_id,
            body.model_dump() if body else {},
        )
    except ValueError as exc:
        _fail(exc)


@router.post("/indents/{indent_id}/issue", response_model=dict)
async def issue_indent(
    indent_id: str,
    access: ContextualAccess = Depends(require_capability(Capability.STORE_STOCK_POST)),
):
    try:
        return await StoreService.issue_indent(
            _tenant(access), access.stock_location_id, access.user_id, indent_id
        )
    except ValueError as exc:
        _fail(exc)


# ── Planning, dashboard and reports ─────────────────────────────────────────


@router.get("/reorder-plan", response_model=list[schemas.ReorderPlanItem])
async def reorder_plan(
    stock_location_id: str | None = None,
    access: ContextualAccess = Depends(require_capability(Capability.STORE_REPORT_VIEW)),
):
    return await StoreService.reorder_plan(
        _tenant(access), access.stock_location_id, stock_location_id
    )


@router.get("/purchase-plan", response_model=list[schemas.ReorderPlanItem])
async def purchase_plan(
    stock_location_id: str | None = None,
    access: ContextualAccess = Depends(require_capability(Capability.STORE_REPORT_VIEW)),
):
    return await StoreService.purchase_plan(
        _tenant(access), access.stock_location_id, stock_location_id
    )


@router.get("/dashboard", response_model=schemas.DashboardResponse)
async def dashboard(
    stock_location_id: str | None = None,
    access: ContextualAccess = Depends(require_capability(Capability.STORE_VIEW)),
):
    return await StoreService.dashboard(
        _tenant(access), access.stock_location_id, stock_location_id
    )


@router.get("/reports/stock-summary", response_model=list[schemas.StockSummaryItem])
async def stock_summary_report(
    stock_location_id: str | None = None,
    access: ContextualAccess = Depends(require_capability(Capability.STORE_REPORT_VIEW)),
):
    return await StoreService.stock_summary_report(
        _tenant(access), access.stock_location_id, stock_location_id
    )


@router.get("/reports/movement", response_model=list[schemas.MovementReportItem])
async def movement_report(
    stock_location_id: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    access: ContextualAccess = Depends(require_capability(Capability.STORE_REPORT_VIEW)),
):
    from datetime import date as _date

    return await StoreService.movement_report(
        _tenant(access),
        access.stock_location_id,
        stock_location_id,
        _date.fromisoformat(date_from) if date_from else None,
        _date.fromisoformat(date_to) if date_to else None,
    )
