"""Stores API - masters, documents, stock, dashboard and reports."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Response, status

from app.core.authorization import AuthContext, authorize
from app.core.rbac.permissions import Permission
from app.modules.stores.service import DOCUMENT_TYPES, StoresError, StoresService

router = APIRouter(prefix="/api/v1/stores", tags=["Stores"])

_ERROR_STATUS = {
    "DOCUMENT_NOT_FOUND": status.HTTP_404_NOT_FOUND,
    "ITEM_NOT_FOUND": status.HTTP_404_NOT_FOUND,
    "CATEGORY_NOT_FOUND": status.HTTP_404_NOT_FOUND,
    "SUPPLIER_NOT_FOUND": status.HTTP_404_NOT_FOUND,
    "LOCATION_NOT_FOUND": status.HTTP_404_NOT_FOUND,
    "UNIT_NOT_FOUND": status.HTTP_404_NOT_FOUND,
    "CUSTOMER_NOT_FOUND": status.HTTP_404_NOT_FOUND,
    "TAX_RATE_NOT_FOUND": status.HTTP_404_NOT_FOUND,
    "SOURCE_DOCUMENT_NOT_FOUND": status.HTTP_404_NOT_FOUND,
    "UNKNOWN_REPORT": status.HTTP_404_NOT_FOUND,
    "INVALID_DOCUMENT_TYPE": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "DOCUMENT_ITEMS_REQUIRED": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "INVALID_QUANTITY": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "INVALID_RATE": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "INVALID_AMOUNT": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "INVALID_DATE": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "INVALID_DATE_RANGE": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "INVALID_ADJUSTMENT_TYPE": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "INVALID_TRANSFER_LOCATION": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "INVALID_QC_QUANTITY": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "INWARD_IS_GENERATED": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "CATEGORY_CODE_NAME_REQUIRED": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "ITEM_CODE_NAME_REQUIRED": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "SUPPLIER_NAME_REQUIRED": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "LOCATION_NAME_REQUIRED": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "UNIT_CODE_NAME_REQUIRED": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "CUSTOMER_NAME_REQUIRED": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "TAX_NAME_REQUIRED": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "DUPLICATE_CATEGORY_CODE": status.HTTP_409_CONFLICT,
    "DUPLICATE_ITEM_CODE": status.HTTP_409_CONFLICT,
    "DUPLICATE_SUPPLIER_CODE": status.HTTP_409_CONFLICT,
    "DUPLICATE_LOCATION_CODE": status.HTTP_409_CONFLICT,
    "DUPLICATE_UNIT_CODE": status.HTTP_409_CONFLICT,
    "DUPLICATE_TAX_NAME": status.HTTP_409_CONFLICT,
    "CATEGORY_IN_USE": status.HTTP_409_CONFLICT,
    "INSUFFICIENT_STOCK": status.HTTP_409_CONFLICT,
    "STOCK_ALREADY_CONSUMED": status.HTTP_409_CONFLICT,
    "STOCK_STATE_MISMATCH": status.HTTP_409_CONFLICT,
    "DOCUMENT_ALREADY_CANCELLED": status.HTTP_409_CONFLICT,
    "DOCUMENT_NOT_DRAFT": status.HTTP_409_CONFLICT,
    "DOCUMENT_NOT_PENDING": status.HTTP_409_CONFLICT,
    "INWARD_NOT_PENDING": status.HTTP_409_CONFLICT,
    "INWARD_ALREADY_POSTED": status.HTTP_409_CONFLICT,
    "RETURN_QUANTITY_EXCEEDED": status.HTTP_409_CONFLICT,
    "QC_QUANTITY_EXCEEDED": status.HTTP_422_UNPROCESSABLE_ENTITY,
}

_DOCUMENT_PERMISSIONS = {
    "PURCHASE": Permission.STORES_PURCHASE_MANAGE,
    "PURCHASE_RETURN": Permission.STORES_PURCHASE_MANAGE,
    "SALE": Permission.STORES_SALE_MANAGE,
    "SALE_RETURN": Permission.STORES_SALE_MANAGE,
    "OUTWARD": Permission.STORES_OUTWARD_MANAGE,
    "ADJUSTMENT": Permission.STORES_STOCK_MANAGE,
}


def _fail(exc: StoresError) -> None:
    raise HTTPException(
        status_code=_ERROR_STATUS.get(str(exc), status.HTTP_400_BAD_REQUEST),
        detail={"error_code": str(exc)},
    )


def _tenant(ctx: AuthContext) -> str:
    if not ctx.institution_id:
        raise HTTPException(status_code=403, detail={"error_code": "TENANT_REQUIRED"})
    return ctx.institution_id


def _document_filters(
    document_type: str | None = None,
    status_filter: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    branch: str | None = None,
    item_id: str | None = None,
    search: str | None = None,
    sort_by: str | None = None,
    sort_dir: str | None = None,
    page: int = 1,
    page_size: int = 25,
) -> dict:
    return {
        "document_type": document_type,
        "status": status_filter,
        "date_from": date_from,
        "date_to": date_to,
        "branch": branch,
        "item_id": item_id,
        "search": search,
        "sort_by": sort_by,
        "sort_dir": sort_dir,
        "page": page,
        "page_size": page_size,
    }


@router.get("/config")
async def stores_config(
    ctx: AuthContext = Depends(authorize(permissions=[Permission.STORES_VIEW])),
):
    return await StoresService.config(_tenant(ctx))


# ── masters ─────────────────────────────────────────────────────────────────
@router.post("/categories", status_code=201)
async def create_category(body: dict, ctx: AuthContext = Depends(authorize(permissions=[Permission.STORES_ITEM_MANAGE]))):
    try:
        return await StoresService.create_category(_tenant(ctx), ctx.user_id, body)
    except StoresError as exc:
        _fail(exc)


@router.put("/categories/{category_id}")
async def update_category(category_id: str, body: dict, ctx: AuthContext = Depends(authorize(permissions=[Permission.STORES_ITEM_MANAGE]))):
    try:
        return await StoresService.update_category(_tenant(ctx), ctx.user_id, category_id, body)
    except StoresError as exc:
        _fail(exc)


@router.delete("/categories/{category_id}")
async def delete_category(category_id: str, ctx: AuthContext = Depends(authorize(permissions=[Permission.STORES_ITEM_MANAGE]))):
    try:
        return await StoresService.delete_category(_tenant(ctx), ctx.user_id, category_id)
    except StoresError as exc:
        _fail(exc)


@router.post("/items", status_code=201)
async def create_item(body: dict, ctx: AuthContext = Depends(authorize(permissions=[Permission.STORES_ITEM_MANAGE]))):
    try:
        return await StoresService.create_item(_tenant(ctx), ctx.user_id, body)
    except StoresError as exc:
        _fail(exc)


@router.put("/items/{item_id}")
async def update_item(item_id: str, body: dict, ctx: AuthContext = Depends(authorize(permissions=[Permission.STORES_ITEM_MANAGE]))):
    try:
        return await StoresService.update_item(_tenant(ctx), ctx.user_id, item_id, body)
    except StoresError as exc:
        _fail(exc)


@router.post("/suppliers", status_code=201)
async def create_supplier(body: dict, ctx: AuthContext = Depends(authorize(permissions=[Permission.STORES_ITEM_MANAGE]))):
    try:
        return await StoresService.create_supplier(_tenant(ctx), ctx.user_id, body)
    except StoresError as exc:
        _fail(exc)


@router.put("/suppliers/{supplier_id}")
async def update_supplier(supplier_id: str, body: dict, ctx: AuthContext = Depends(authorize(permissions=[Permission.STORES_ITEM_MANAGE]))):
    try:
        return await StoresService.update_supplier(_tenant(ctx), ctx.user_id, supplier_id, body)
    except StoresError as exc:
        _fail(exc)


@router.post("/locations", status_code=201)
async def create_location(body: dict, ctx: AuthContext = Depends(authorize(permissions=[Permission.STORES_ITEM_MANAGE]))):
    try:
        return await StoresService.create_location(_tenant(ctx), ctx.user_id, body)
    except StoresError as exc:
        _fail(exc)


@router.put("/locations/{location_id}")
async def update_location(location_id: str, body: dict, ctx: AuthContext = Depends(authorize(permissions=[Permission.STORES_ITEM_MANAGE]))):
    try:
        return await StoresService.update_location(_tenant(ctx), ctx.user_id, location_id, body)
    except StoresError as exc:
        _fail(exc)


@router.post("/units", status_code=201)
async def create_unit(body: dict, ctx: AuthContext = Depends(authorize(permissions=[Permission.STORES_ITEM_MANAGE]))):
    try:
        return await StoresService.create_unit(_tenant(ctx), ctx.user_id, body)
    except StoresError as exc:
        _fail(exc)


@router.put("/units/{unit_id}")
async def update_unit(unit_id: str, body: dict, ctx: AuthContext = Depends(authorize(permissions=[Permission.STORES_ITEM_MANAGE]))):
    try:
        return await StoresService.update_unit(_tenant(ctx), ctx.user_id, unit_id, body)
    except StoresError as exc:
        _fail(exc)


@router.post("/customers", status_code=201)
async def create_customer(body: dict, ctx: AuthContext = Depends(authorize(permissions=[Permission.STORES_ITEM_MANAGE]))):
    try:
        return await StoresService.create_customer(_tenant(ctx), ctx.user_id, body)
    except StoresError as exc:
        _fail(exc)


@router.put("/customers/{customer_id}")
async def update_customer(customer_id: str, body: dict, ctx: AuthContext = Depends(authorize(permissions=[Permission.STORES_ITEM_MANAGE]))):
    try:
        return await StoresService.update_customer(_tenant(ctx), ctx.user_id, customer_id, body)
    except StoresError as exc:
        _fail(exc)


@router.post("/tax-rates", status_code=201)
async def create_tax_rate(body: dict, ctx: AuthContext = Depends(authorize(permissions=[Permission.STORES_ITEM_MANAGE]))):
    try:
        return await StoresService.create_tax_rate(_tenant(ctx), ctx.user_id, body)
    except StoresError as exc:
        _fail(exc)


@router.put("/tax-rates/{tax_id}")
async def update_tax_rate(tax_id: str, body: dict, ctx: AuthContext = Depends(authorize(permissions=[Permission.STORES_ITEM_MANAGE]))):
    try:
        return await StoresService.update_tax_rate(_tenant(ctx), ctx.user_id, tax_id, body)
    except StoresError as exc:
        _fail(exc)


# ── documents ───────────────────────────────────────────────────────────────
@router.get("/documents")
async def list_documents(
    document_type: str | None = None,
    status_filter: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    branch: str | None = None,
    item_id: str | None = None,
    search: str | None = None,
    sort_by: str | None = None,
    sort_dir: str | None = None,
    page: int = 1,
    page_size: int = 25,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.STORES_VIEW])),
):
    try:
        return await StoresService.list_documents(
            _tenant(ctx),
            _document_filters(document_type, status_filter, date_from, date_to, branch,
                              item_id, search, sort_by, sort_dir, page, page_size),
        )
    except StoresError as exc:
        _fail(exc)


@router.get("/documents/export")
async def export_documents(
    format: str = "excel",
    document_type: str | None = None,
    status_filter: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    branch: str | None = None,
    item_id: str | None = None,
    search: str | None = None,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.STORES_REPORT_EXPORT])),
):
    try:
        data = await StoresService.export_documents(
            _tenant(ctx),
            _document_filters(document_type, status_filter, date_from, date_to, branch,
                              item_id, search),
            format,
        )
    except StoresError as exc:
        _fail(exc)
    media_type = (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        if format == "excel" else "application/pdf"
    )
    filename = "Stores_Register.xlsx" if format == "excel" else "Stores_Register.pdf"
    return Response(content=data, media_type=media_type,
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@router.get("/documents/print")
async def print_documents(
    document_type: str | None = None,
    status_filter: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    branch: str | None = None,
    item_id: str | None = None,
    search: str | None = None,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.STORES_VIEW])),
):
    try:
        data = await StoresService.export_documents(
            _tenant(ctx),
            _document_filters(document_type, status_filter, date_from, date_to, branch,
                              item_id, search),
            "pdf",
        )
    except StoresError as exc:
        _fail(exc)
    return Response(content=data, media_type="application/pdf",
                    headers={"Content-Disposition": 'inline; filename="Stores_Register.pdf"'})


@router.post("/documents", status_code=201)
async def create_document(
    body: dict,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.STORES_VIEW])),
):
    doc_type = str(body.get("document_type") or "").upper()
    if doc_type not in DOCUMENT_TYPES:
        raise HTTPException(status_code=422, detail={"error_code": "INVALID_DOCUMENT_TYPE"})
    required = _DOCUMENT_PERMISSIONS.get(doc_type)
    if required is not None and required.value not in (ctx.permissions or []):
        raise HTTPException(status_code=403, detail={"error_code": "INSUFFICIENT_PERMISSIONS"})
    try:
        return await StoresService.create_document(_tenant(ctx), ctx.user_id, body)
    except StoresError as exc:
        _fail(exc)


@router.get("/documents/{document_id}")
async def document_detail(
    document_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.STORES_VIEW])),
):
    try:
        return await StoresService.document_detail(_tenant(ctx), document_id)
    except StoresError as exc:
        _fail(exc)


@router.get("/documents/{document_id}/print")
async def print_document(
    document_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.STORES_VIEW])),
):
    try:
        data = await StoresService.document_pdf(_tenant(ctx), document_id)
    except StoresError as exc:
        _fail(exc)
    return Response(content=data, media_type="application/pdf",
                    headers={"Content-Disposition": 'inline; filename="Store_Document.pdf"'})


@router.post("/documents/{document_id}/submit")
async def submit_document(
    document_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.STORES_VIEW])),
):
    try:
        return await StoresService.submit_document(_tenant(ctx), ctx.user_id, document_id)
    except StoresError as exc:
        _fail(exc)


@router.post("/documents/{document_id}/approve")
async def approve_document(
    document_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.STORES_PURCHASE_APPROVE])),
):
    try:
        return await StoresService.approve_document(_tenant(ctx), ctx.user_id, document_id)
    except StoresError as exc:
        _fail(exc)


@router.post("/documents/{document_id}/confirm-inward")
async def confirm_inward(
    document_id: str,
    body: dict | None = None,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.STORES_INWARD_MANAGE])),
):
    try:
        return await StoresService.confirm_inward(_tenant(ctx), ctx.user_id, document_id, body or {})
    except StoresError as exc:
        _fail(exc)


@router.post("/documents/{document_id}/cancel")
async def cancel_document(
    document_id: str,
    body: dict | None = None,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.STORES_PURCHASE_APPROVE])),
):
    try:
        return await StoresService.cancel_document(
            _tenant(ctx), ctx.user_id, document_id, (body or {}).get("reason")
        )
    except StoresError as exc:
        _fail(exc)


# ── stock ───────────────────────────────────────────────────────────────────
@router.get("/stock")
async def stock_overview(
    location_id: str | None = None,
    item_id: str | None = None,
    search: str | None = None,
    low_only: bool = False,
    out_only: bool = False,
    page: int = 1,
    page_size: int = 25,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.STORES_VIEW])),
):
    return await StoresService.stock_overview(
        _tenant(ctx),
        {"location_id": location_id, "item_id": item_id, "search": search,
         "low_only": low_only, "out_only": out_only, "page": page, "page_size": page_size},
    )


@router.get("/stock/movements")
async def stock_movements(
    item_id: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.STORES_VIEW])),
):
    return await StoresService.stock_movements(
        _tenant(ctx), {"item_id": item_id, "date_from": date_from, "date_to": date_to}
    )


# ── dashboard ──────────────────────────────────────────────────────────────
@router.get("/dashboard")
async def stores_dashboard(
    date_from: str | None = None,
    date_to: str | None = None,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.STORES_VIEW])),
):
    try:
        return await StoresService.dashboard(
            _tenant(ctx), {"date_from": date_from, "date_to": date_to}
        )
    except StoresError as exc:
        _fail(exc)


# ── reports ────────────────────────────────────────────────────────────────
@router.get("/reports/{report}")
async def store_report(
    report: str,
    date_from: str | None = None,
    date_to: str | None = None,
    branch: str | None = None,
    item_id: str | None = None,
    search: str | None = None,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.STORES_REPORT_VIEW])),
):
    try:
        return await StoresService.report(
            _tenant(ctx), report,
            {"date_from": date_from, "date_to": date_to, "branch": branch,
             "item_id": item_id, "search": search},
        )
    except StoresError as exc:
        _fail(exc)


@router.get("/reports/{report}/export")
async def export_store_report(
    report: str,
    format: str = "excel",
    date_from: str | None = None,
    date_to: str | None = None,
    branch: str | None = None,
    item_id: str | None = None,
    search: str | None = None,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.STORES_REPORT_EXPORT])),
):
    try:
        data = await StoresService.export_report(
            _tenant(ctx), report,
            {"date_from": date_from, "date_to": date_to, "branch": branch,
             "item_id": item_id, "search": search},
            format,
        )
    except StoresError as exc:
        _fail(exc)
    media_type = (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        if format == "excel" else "application/pdf"
    )
    extension = "xlsx" if format == "excel" else "pdf"
    return Response(content=data, media_type=media_type,
                    headers={"Content-Disposition": f'attachment; filename="Store_Report.{extension}"'})
