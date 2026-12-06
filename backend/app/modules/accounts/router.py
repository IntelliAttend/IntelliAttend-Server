"""Accounts API. Every route is capability-gated and tenant-scoped."""

from fastapi import APIRouter, Depends, HTTPException, Response, status

from app.core.authorization import AuthContext, authorize
from app.core.rbac.permissions import Permission
from app.modules.accounts.service import AccountsError, AccountsService

router = APIRouter(prefix="/api/v1/accounts", tags=["Accounts"])

_ERROR_STATUS = {
    "VOUCHER_NOT_FOUND": status.HTTP_404_NOT_FOUND,
    "EXPENSE_NOT_FOUND": status.HTTP_404_NOT_FOUND,
    "FUEL_ENTRY_NOT_FOUND": status.HTTP_404_NOT_FOUND,
    "CHEQUE_NOT_FOUND": status.HTTP_404_NOT_FOUND,
    "UNBALANCED_VOUCHER": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "INVALID_VOUCHER_LINE": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "INVALID_VOUCHER_TYPE": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "INVALID_VOUCHER_ACCOUNT": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "INVALID_AMOUNT": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "INVALID_DATE": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "DUPLICATE_FUEL_ENTRY": status.HTTP_409_CONFLICT,
    "FUEL_ENTRY_REQUIRED": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "INVALID_FUEL_ENTRY": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "INVALID_FUEL_QUANTITY": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "INVALID_FUEL_AMOUNT": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "INVALID_FUEL_READING": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "FUEL_READING_BEHIND_PREVIOUS": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "INVALID_FUEL_TYPE": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "INVALID_FUEL_STATION": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "DUPLICATE_CHEQUE": status.HTTP_409_CONFLICT,
    "CHEQUE_NO_REQUIRED": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "INVALID_CHEQUE_NO": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "INVALID_BANK_NAME": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "DUPLICATE_HEAD_CODE": status.HTTP_409_CONFLICT,
    "DUPLICATE_ACCOUNT_CODE": status.HTTP_409_CONFLICT,
    "DUPLICATE_VEHICLE": status.HTTP_409_CONFLICT,
    "VEHICLE_NOT_FOUND": status.HTTP_404_NOT_FOUND,
    "VEHICLE_INACTIVE": status.HTTP_409_CONFLICT,
    "VEHICLE_EXPENSE_NOT_FOUND": status.HTTP_404_NOT_FOUND,
    "VEHICLE_EXPENSE_REQUIRED": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "INVALID_VEHICLE_EXPENSE": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "VEHICLE_REQUIRED": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "INVALID_VEHICLE_CATEGORY": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "INVALID_VEHICLE_NUMBER": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "INVALID_VEHICLE_NAME": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "INVALID_VEHICLE_TYPE": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "INVALID_DRIVER_NAME": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "INVALID_EXPENSE_ACCOUNT": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "VOUCHER_ALREADY_CANCELLED": status.HTTP_409_CONFLICT,
    "VOUCHER_NOT_APPROVABLE": status.HTTP_409_CONFLICT,
    "VOUCHER_NOT_POSTABLE": status.HTTP_409_CONFLICT,
    "VOUCHER_NOT_EDITABLE": status.HTTP_409_CONFLICT,
    "DUPLICATE_VOUCHER_NUMBER": status.HTTP_409_CONFLICT,
    "ARTIFACT_NOT_FOUND": status.HTTP_404_NOT_FOUND,
    "ARTIFACT_ALREADY_BOUND": status.HTTP_409_CONFLICT,
    "ARTIFACT_LIMIT": status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
    "MODULE_NOT_ENABLED": status.HTTP_403_FORBIDDEN,
    "CHEQUE_STATE_UNCHANGED": status.HTTP_409_CONFLICT,
    "PARTY_REQUIRED": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "INVALID_PARTY_NAME": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "NARRATION_TOO_LONG": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "INVALID_IDEMPOTENCY_KEY": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "INVALID_PAYMENT_MODE": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "PAYMENT_MODE_ACCOUNT_MISMATCH": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "DATE_OUTSIDE_FINANCIAL_YEAR": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "DATE_OUTSIDE_ALLOWED_PERIOD": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "FUTURE_DATE_NOT_ALLOWED": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "PAST_DATE_NOT_ALLOWED": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "ACCOUNT_HEAD_MISMATCH": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "ACCOUNT_REQUIRED": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "CASH_ACCOUNT_REQUIRED": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "CONTRA_REQUIRES_CASH_BANK": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "CONTRA_ACCOUNTS_MUST_DIFFER": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "TOO_MANY_ATTACHMENTS": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "INVALID_NUMBER_FORMAT": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "PAYMENT_MODES_REQUIRED": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "INVALID_EXPORT_FORMAT": status.HTTP_400_BAD_REQUEST,
}


def _fail(exc: AccountsError) -> None:
    raise HTTPException(
        status_code=_ERROR_STATUS.get(str(exc), status.HTTP_400_BAD_REQUEST),
        detail={"error_code": str(exc)},
    )


def _tenant(ctx: AuthContext) -> str:
    if not ctx.institution_id:
        raise HTTPException(status_code=403, detail={"error_code": "TENANT_REQUIRED"})
    return ctx.institution_id


def _voucher_filters(
    voucher_type: str | None,
    voucher_status: str | None,
    date_from: str | None,
    date_to: str | None,
    search: str | None,
    head_id: str | None,
    payment_mode: str | None,
    party: str | None,
    sort_by: str | None,
    sort_dir: str | None,
    page: int = 1,
    page_size: int = 20,
    source_domain: str | None = None,
    vehicle_id: str | None = None,
    vehicle_number: str | None = None,
    expense_category: str | None = None,
    account_id: str | None = None,
    voucher_id: str | None = None,
    voucher_no: str | None = None,
    debit_account_id: str | None = None,
    credit_account_id: str | None = None,
    amount_min: str | None = None,
    amount_max: str | None = None,
    fuel_type: str | None = None,
) -> dict:
    return {
        "voucher_type": voucher_type,
        "status": voucher_status,
        "date_from": date_from,
        "date_to": date_to,
        "search": search,
        "head_id": head_id,
        "payment_mode": payment_mode,
        "party": party,
        "sort_by": sort_by,
        "sort_dir": sort_dir,
        "page": page,
        "page_size": page_size,
        "source_domain": source_domain,
        "vehicle_id": vehicle_id,
        "vehicle_number": vehicle_number,
        "expense_category": expense_category,
        "account_id": account_id,
        "voucher_id": voucher_id,
        "voucher_no": voucher_no,
        "debit_account_id": debit_account_id,
        "credit_account_id": credit_account_id,
        "amount_min": amount_min,
        "amount_max": amount_max,
        "fuel_type": fuel_type,
    }


@router.get("/settings")
async def get_settings(ctx: AuthContext = Depends(authorize(permissions=[Permission.ACCOUNTS_VIEW]))):
    return await AccountsService.get_settings(_tenant(ctx))


@router.put("/settings")
async def update_settings(
    body: dict,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ACCOUNTS_SETTINGS_MANAGE])),
):
    return await AccountsService.update_settings(_tenant(ctx), ctx.user_id, body)


@router.get("/account-heads")
async def list_heads(ctx: AuthContext = Depends(authorize(permissions=[Permission.ACCOUNTS_VIEW]))):
    return await AccountsService.list_heads(_tenant(ctx))


@router.post("/account-heads", status_code=201)
async def create_head(
    body: dict,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ACCOUNTS_LEDGER_MANAGE])),
):
    try:
        return await AccountsService.create_head(_tenant(ctx), ctx.user_id, body)
    except AccountsError as exc:
        _fail(exc)


@router.get("/accounts")
async def list_accounts(ctx: AuthContext = Depends(authorize(permissions=[Permission.ACCOUNTS_VIEW]))):
    return await AccountsService.list_accounts(_tenant(ctx))


@router.post("/accounts", status_code=201)
async def create_account(
    body: dict,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ACCOUNTS_LEDGER_MANAGE])),
):
    try:
        return await AccountsService.create_account(_tenant(ctx), ctx.user_id, body)
    except AccountsError as exc:
        _fail(exc)


@router.get("/dashboard")
async def dashboard(
    date_from: str | None = None,
    date_to: str | None = None,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ACCOUNTS_DASHBOARD_VIEW])),
):
    try:
        return await AccountsService.dashboard(
            _tenant(ctx), {"date_from": date_from, "date_to": date_to}
        )
    except AccountsError as exc:
        _fail(exc)


@router.get("/vouchers")
async def list_vouchers(
    voucher_type: str | None = None,
    voucher_status: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    search: str | None = None,
    head_id: str | None = None,
    payment_mode: str | None = None,
    party: str | None = None,
    sort_by: str | None = None,
    sort_dir: str | None = None,
    page: int = 1,
    page_size: int = 20,
    source_domain: str | None = None,
    vehicle_id: str | None = None,
    vehicle_number: str | None = None,
    expense_category: str | None = None,
    account_id: str | None = None,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ACCOUNTS_VIEW])),
):
    return await AccountsService.list_vouchers_page(
        _tenant(ctx),
        _voucher_filters(
            voucher_type, voucher_status, date_from, date_to, search, head_id,
            payment_mode, party, sort_by, sort_dir, page, page_size,
            source_domain, vehicle_id, vehicle_number, expense_category, account_id,
        ),
    )


@router.get("/vouchers/config")
async def voucher_config(
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ACCOUNTS_VIEW])),
):
    return await AccountsService.voucher_config(_tenant(ctx))


@router.get("/vouchers/export/{format}")
async def export_vouchers(
    format: str,
    voucher_type: str | None = None,
    voucher_status: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    search: str | None = None,
    head_id: str | None = None,
    payment_mode: str | None = None,
    party: str | None = None,
    sort_by: str | None = None,
    sort_dir: str | None = None,
    source_domain: str | None = None,
    vehicle_id: str | None = None,
    vehicle_number: str | None = None,
    expense_category: str | None = None,
    account_id: str | None = None,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ACCOUNTS_REPORT_EXPORT])),
):
    try:
        data = await AccountsService.export_vouchers(
            _tenant(ctx),
            _voucher_filters(
                voucher_type, voucher_status, date_from, date_to, search, head_id,
                payment_mode, party, sort_by, sort_dir,
                source_domain=source_domain,
                vehicle_id=vehicle_id,
                vehicle_number=vehicle_number,
                expense_category=expense_category,
                account_id=account_id,
            ),
            format,
        )
    except AccountsError as exc:
        _fail(exc)
    media_type = (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        if format == "excel"
        else "application/pdf"
    )
    extension = "xlsx" if format == "excel" else "pdf"
    return Response(
        content=data,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="Voucher_Register.{extension}"'
        },
    )


@router.get("/vouchers/next-number")
async def next_voucher_number(
    voucher_type: str = "PAYMENT",
    voucher_date: str | None = None,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ACCOUNTS_VIEW])),
):
    try:
        return await AccountsService.preview_voucher_number(
            _tenant(ctx), voucher_type, voucher_date
        )
    except AccountsError as exc:
        _fail(exc)


@router.get("/vouchers/parties")
async def voucher_parties(
    search: str | None = None,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ACCOUNTS_VIEW])),
):
    return await AccountsService.voucher_parties(_tenant(ctx), search)


@router.get("/vouchers/{voucher_id}/pdf")
async def voucher_pdf(
    voucher_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ACCOUNTS_VIEW])),
):
    try:
        data = await AccountsService.voucher_pdf(_tenant(ctx), voucher_id)
    except AccountsError as exc:
        _fail(exc)
    return Response(
        content=data,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'inline; filename="Voucher_{voucher_id[:8]}.pdf"'
        },
    )


@router.post("/vouchers", status_code=201)
async def create_voucher(
    body: dict,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ACCOUNTS_VOUCHER_CREATE])),
):
    try:
        return await AccountsService.create_voucher(_tenant(ctx), ctx.user_id, body)
    except AccountsError as exc:
        _fail(exc)


@router.post("/vouchers/entry", status_code=201)
async def create_voucher_entry(
    body: dict,
    response: Response,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ACCOUNTS_VOUCHER_CREATE])),
):
    try:
        result = await AccountsService.create_voucher_entry(
            _tenant(ctx),
            ctx.user_id,
            body,
            can_post=Permission.ACCOUNTS_VOUCHER_APPROVE in ctx.permissions,
        )
        if result.get("duplicate"):
            response.status_code = status.HTTP_200_OK
        return result
    except AccountsError as exc:
        _fail(exc)


@router.get("/vouchers/{voucher_id}")
async def get_voucher(
    voucher_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ACCOUNTS_VIEW])),
):
    try:
        return await AccountsService.get_voucher(_tenant(ctx), voucher_id)
    except AccountsError as exc:
        _fail(exc)


@router.put("/vouchers/{voucher_id}")
async def update_voucher(
    voucher_id: str,
    body: dict,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ACCOUNTS_VOUCHER_EDIT])),
):
    try:
        return await AccountsService.update_voucher_entry(
            _tenant(ctx),
            ctx.user_id,
            voucher_id,
            body,
            can_post=Permission.ACCOUNTS_VOUCHER_APPROVE in ctx.permissions,
        )
    except AccountsError as exc:
        _fail(exc)


@router.post("/vouchers/{voucher_id}/approve")
async def approve_voucher(
    voucher_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ACCOUNTS_VOUCHER_APPROVE])),
):
    try:
        return await AccountsService.approve_voucher(_tenant(ctx), ctx.user_id, voucher_id)
    except AccountsError as exc:
        _fail(exc)


@router.post("/vouchers/{voucher_id}/post")
async def post_voucher(
    voucher_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ACCOUNTS_VOUCHER_CREATE])),
):
    try:
        return await AccountsService.post_voucher(_tenant(ctx), ctx.user_id, voucher_id)
    except AccountsError as exc:
        _fail(exc)


@router.post("/vouchers/{voucher_id}/cancel")
async def cancel_voucher(
    voucher_id: str,
    body: dict | None = None,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ACCOUNTS_VOUCHER_CANCEL])),
):
    try:
        return await AccountsService.cancel_voucher(
            _tenant(ctx), ctx.user_id, voucher_id, (body or {}).get("reason")
        )
    except AccountsError as exc:
        _fail(exc)


@router.get("/vehicles")
async def list_vehicles(ctx: AuthContext = Depends(authorize(permissions=[Permission.ACCOUNTS_VEHICLE_EXPENSE_MANAGE]))):
    return await AccountsService.list_vehicles(_tenant(ctx))


@router.post("/vehicles", status_code=201)
async def create_vehicle(
    body: dict,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ACCOUNTS_VEHICLE_EXPENSE_MANAGE])),
):
    try:
        return await AccountsService.create_vehicle(_tenant(ctx), body)
    except AccountsError as exc:
        _fail(exc)


@router.get("/vehicle-expenses")
async def list_vehicle_expenses(
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ACCOUNTS_VEHICLE_EXPENSE_MANAGE])),
):
    return await AccountsService.list_vehicle_expenses(_tenant(ctx))


@router.post("/vehicle-expenses", status_code=201)
async def create_vehicle_expense(
    body: dict,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ACCOUNTS_VEHICLE_EXPENSE_MANAGE])),
):
    try:
        return await AccountsService.create_vehicle_expense(_tenant(ctx), ctx.user_id, body)
    except AccountsError as exc:
        _fail(exc)


@router.post("/vehicle-expenses/{expense_id}/approve")
async def approve_vehicle_expense(
    expense_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ACCOUNTS_VEHICLE_EXPENSE_APPROVE])),
):
    try:
        return await AccountsService.approve_vehicle_expense(_tenant(ctx), ctx.user_id, expense_id)
    except AccountsError as exc:
        _fail(exc)


@router.get("/vehicle-expenses/config")
async def vehicle_expense_config(
    ctx: AuthContext = Depends(
        authorize(permissions=[Permission.ACCOUNTS_VEHICLE_EXPENSE_VIEW])
    ),
):
    return await AccountsService.vehicle_expense_config(_tenant(ctx))


@router.get("/vehicle-expenses/report")
async def vehicle_expense_report(
    date_from: str | None = None,
    date_to: str | None = None,
    vehicle_id: str | None = None,
    category: str | None = None,
    ctx: AuthContext = Depends(
        authorize(permissions=[Permission.ACCOUNTS_VEHICLE_EXPENSE_VIEW])
    ),
):
    try:
        return await AccountsService.vehicle_expense_report(
            _tenant(ctx),
            {
                "date_from": date_from,
                "date_to": date_to,
                "vehicle_id": vehicle_id,
                "category": category,
            },
        )
    except AccountsError as exc:
        _fail(exc)


@router.get("/vehicle-expenses/export/{format}")
async def export_vehicle_expenses(
    format: str,
    date_from: str | None = None,
    date_to: str | None = None,
    search: str | None = None,
    payment_mode: str | None = None,
    vehicle_id: str | None = None,
    head_id: str | None = None,
    account_id: str | None = None,
    expense_category: str | None = None,
    voucher_status: str | None = None,
    sort_by: str | None = None,
    sort_dir: str | None = None,
    ctx: AuthContext = Depends(
        authorize(permissions=[Permission.ACCOUNTS_VEHICLE_EXPENSE_EXPORT])
    ),
):
    try:
        data = await AccountsService.vehicle_expense_export(
            _tenant(ctx),
            _voucher_filters(
                "PAYMENT",
                voucher_status,
                date_from,
                date_to,
                search,
                head_id,
                payment_mode,
                None,
                sort_by,
                sort_dir,
                source_domain="VEHICLE_EXPENSE",
                vehicle_id=vehicle_id,
                expense_category=expense_category,
                account_id=account_id,
            ),
            format,
        )
    except AccountsError as exc:
        _fail(exc)
    media_type = (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        if format == "excel"
        else "application/pdf"
    )
    extension = "xlsx" if format == "excel" else "pdf"
    return Response(
        content=data,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="Vehicle_Expenses.{extension}"'
        },
    )


@router.post("/vehicle-expenses/entry", status_code=201)
async def create_vehicle_expense_voucher(
    body: dict,
    response: Response,
    ctx: AuthContext = Depends(
        authorize(permissions=[Permission.ACCOUNTS_VEHICLE_EXPENSE_CREATE])
    ),
):
    try:
        result = await AccountsService.create_voucher_entry(
            _tenant(ctx),
            ctx.user_id,
            {**body, "voucher_type": "PAYMENT"},
            can_post=Permission.ACCOUNTS_VOUCHER_APPROVE in ctx.permissions,
        )
        if result.get("duplicate"):
            response.status_code = status.HTTP_200_OK
        return result
    except AccountsError as exc:
        _fail(exc)


@router.put("/vehicle-expenses/vouchers/{voucher_id}")
async def update_vehicle_expense_voucher(
    voucher_id: str,
    body: dict,
    ctx: AuthContext = Depends(
        authorize(permissions=[Permission.ACCOUNTS_VEHICLE_EXPENSE_EDIT])
    ),
):
    try:
        return await AccountsService.update_voucher_entry(
            _tenant(ctx),
            ctx.user_id,
            voucher_id,
            {**body, "voucher_type": "PAYMENT"},
            can_post=Permission.ACCOUNTS_VOUCHER_APPROVE in ctx.permissions,
        )
    except AccountsError as exc:
        _fail(exc)


@router.post("/vehicle-expenses/vouchers/{voucher_id}/cancel")
async def cancel_vehicle_expense_voucher(
    voucher_id: str,
    body: dict | None = None,
    ctx: AuthContext = Depends(
        authorize(permissions=[Permission.ACCOUNTS_VEHICLE_EXPENSE_CANCEL])
    ),
):
    try:
        return await AccountsService.cancel_voucher(
            _tenant(ctx), ctx.user_id, voucher_id, (body or {}).get("reason")
        )
    except AccountsError as exc:
        _fail(exc)


@router.get("/vehicle-expenses/vouchers/{voucher_id}/pdf")
async def vehicle_expense_voucher_pdf(
    voucher_id: str,
    ctx: AuthContext = Depends(
        authorize(permissions=[Permission.ACCOUNTS_VEHICLE_EXPENSE_PRINT])
    ),
):
    try:
        data = await AccountsService.voucher_pdf(_tenant(ctx), voucher_id)
    except AccountsError as exc:
        _fail(exc)
    return Response(
        content=data,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'inline; filename="Vehicle_Voucher_{voucher_id[:8]}.pdf"'
        },
    )


@router.get("/vehicle-expenses/vouchers/{voucher_id}/excel")
async def vehicle_expense_voucher_excel(
    voucher_id: str,
    ctx: AuthContext = Depends(
        authorize(permissions=[Permission.ACCOUNTS_VEHICLE_EXPENSE_EXPORT])
    ),
):
    try:
        data = await AccountsService.vehicle_expense_voucher_excel(
            _tenant(ctx), voucher_id
        )
    except AccountsError as exc:
        _fail(exc)
    return Response(
        content=data,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f'attachment; filename="Vehicle_Voucher_{voucher_id[:8]}.xlsx"'
        },
    )


@router.get("/fuel-entries")
async def list_fuel_entries(
    vehicle_number: str | None = None,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ACCOUNTS_FUEL_MANAGE])),
):
    return await AccountsService.list_fuel_entries(
        _tenant(ctx), {"vehicle_number": vehicle_number} if vehicle_number else None
    )


@router.post("/fuel-entries", status_code=201)
async def create_fuel_entry(
    body: dict,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ACCOUNTS_FUEL_MANAGE])),
):
    try:
        return await AccountsService.create_fuel_entry(_tenant(ctx), ctx.user_id, body)
    except AccountsError as exc:
        _fail(exc)


@router.post("/fuel-entries/{entry_id}/approve")
async def approve_fuel_entry(
    entry_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ACCOUNTS_FUEL_APPROVE])),
):
    try:
        return await AccountsService.approve_fuel_entry(_tenant(ctx), ctx.user_id, entry_id)
    except AccountsError as exc:
        _fail(exc)


@router.get("/fuel-entries/reports")
async def fuel_reports(
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ACCOUNTS_REPORT_VIEW])),
):
    rows = await AccountsService.list_fuel_entries(_tenant(ctx))
    return {"rows": rows, "summary": {"count": len(rows)}}


# ── voucher-backed fuel entry module ────────────────────────────────────────
@router.get("/fuel-entry/config")
async def fuel_entry_config(
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ACCOUNTS_FUEL_VIEW])),
):
    return await AccountsService.fuel_entry_config(_tenant(ctx))


@router.get("/fuel-entry/report")
async def fuel_entry_report(
    date_from: str | None = None,
    date_to: str | None = None,
    vehicle_id: str | None = None,
    payment_mode: str | None = None,
    fuel_type: str | None = None,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ACCOUNTS_FUEL_VIEW])),
):
    try:
        return await AccountsService.fuel_entry_report(
            _tenant(ctx),
            {
                "date_from": date_from,
                "date_to": date_to,
                "vehicle_id": vehicle_id,
                "payment_mode": payment_mode,
                "fuel_type": fuel_type,
            },
        )
    except AccountsError as exc:
        _fail(exc)


@router.get("/fuel-entry/list")
async def list_fuel_entry_vouchers(
    search: str | None = None,
    voucher_no: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    payment_mode: str | None = None,
    account_id: str | None = None,
    debit_account_id: str | None = None,
    credit_account_id: str | None = None,
    amount_min: str | None = None,
    amount_max: str | None = None,
    fuel_type: str | None = None,
    vehicle_id: str | None = None,
    vehicle_number: str | None = None,
    voucher_status: str | None = None,
    sort_by: str | None = None,
    sort_dir: str | None = None,
    page: int = 1,
    page_size: int = 20,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ACCOUNTS_FUEL_VIEW])),
):
    return await AccountsService.list_vouchers_page(
        _tenant(ctx),
        _voucher_filters(
            "PAYMENT", voucher_status, date_from, date_to, search, None,
            payment_mode, None, sort_by, sort_dir, page, page_size,
            source_domain="FUEL_ENTRY", vehicle_id=vehicle_id,
            vehicle_number=vehicle_number, account_id=account_id,
            voucher_no=voucher_no, debit_account_id=debit_account_id,
            credit_account_id=credit_account_id, amount_min=amount_min,
            amount_max=amount_max, fuel_type=fuel_type,
        ),
    )


@router.get("/fuel-entry/summary")
async def fuel_entry_summary(
    search: str | None = None,
    voucher_no: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    payment_mode: str | None = None,
    account_id: str | None = None,
    debit_account_id: str | None = None,
    credit_account_id: str | None = None,
    amount_min: str | None = None,
    amount_max: str | None = None,
    fuel_type: str | None = None,
    vehicle_id: str | None = None,
    vehicle_number: str | None = None,
    voucher_status: str | None = None,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ACCOUNTS_FUEL_VIEW])),
):
    return await AccountsService.fuel_entry_summary(
        _tenant(ctx),
        _voucher_filters(
            "PAYMENT", voucher_status, date_from, date_to, search, None,
            payment_mode, None, None, None, 1, 1,
            source_domain="FUEL_ENTRY", vehicle_id=vehicle_id,
            vehicle_number=vehicle_number, account_id=account_id,
            voucher_no=voucher_no, debit_account_id=debit_account_id,
            credit_account_id=credit_account_id, amount_min=amount_min,
            amount_max=amount_max, fuel_type=fuel_type,
        ),
    )


@router.post("/fuel-entry/entry", status_code=201)
async def create_fuel_entry_voucher(
    body: dict,
    response: Response,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ACCOUNTS_FUEL_CREATE])),
):
    try:
        result = await AccountsService.create_voucher_entry(
            _tenant(ctx),
            ctx.user_id,
            {**body, "voucher_type": "PAYMENT"},
            can_post=Permission.ACCOUNTS_VOUCHER_APPROVE in ctx.permissions,
        )
        if result.get("duplicate"):
            response.status_code = status.HTTP_200_OK
        return result
    except AccountsError as exc:
        _fail(exc)


@router.put("/fuel-entry/vouchers/{voucher_id}")
async def update_fuel_entry_voucher(
    voucher_id: str,
    body: dict,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ACCOUNTS_FUEL_EDIT])),
):
    try:
        return await AccountsService.update_voucher_entry(
            _tenant(ctx),
            ctx.user_id,
            voucher_id,
            {**body, "voucher_type": "PAYMENT"},
            can_post=Permission.ACCOUNTS_VOUCHER_APPROVE in ctx.permissions,
        )
    except AccountsError as exc:
        _fail(exc)


@router.post("/fuel-entry/vouchers/{voucher_id}/cancel")
async def cancel_fuel_entry_voucher(
    voucher_id: str,
    body: dict | None = None,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ACCOUNTS_FUEL_CANCEL])),
):
    try:
        return await AccountsService.cancel_voucher(
            _tenant(ctx), ctx.user_id, voucher_id, (body or {}).get("reason")
        )
    except AccountsError as exc:
        _fail(exc)


@router.get("/fuel-entry/vouchers/{voucher_id}/pdf")
async def fuel_entry_voucher_pdf(
    voucher_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ACCOUNTS_FUEL_PRINT])),
):
    try:
        data = await AccountsService.voucher_pdf(_tenant(ctx), voucher_id)
    except AccountsError as exc:
        _fail(exc)
    return Response(
        content=data,
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="Fuel_Voucher_{voucher_id[:8]}.pdf"'},
    )


@router.get("/fuel-entry/vouchers/{voucher_id}/excel")
async def fuel_entry_voucher_excel(
    voucher_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ACCOUNTS_FUEL_EXPORT])),
):
    try:
        item = await AccountsService._voucher_list_item(_tenant(ctx), voucher_id)
        if item.get("source_domain") != "FUEL_ENTRY":
            raise AccountsError("FUEL_ENTRY_NOT_FOUND")
        institution = await AccountsService._institution_row(_tenant(ctx))
        from app.modules.accounts.exports import export_fuel_entries_excel

        data = export_fuel_entries_excel([item], institution, {"Voucher": item["voucher_no"]})
    except AccountsError as exc:
        _fail(exc)
    return Response(
        content=data,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="Fuel_Voucher_{voucher_id[:8]}.xlsx"'},
    )


@router.get("/fuel-entry/export/{format}")
async def export_fuel_entries(
    format: str,
    date_from: str | None = None,
    date_to: str | None = None,
    search: str | None = None,
    voucher_no: str | None = None,
    payment_mode: str | None = None,
    vehicle_id: str | None = None,
    vehicle_number: str | None = None,
    account_id: str | None = None,
    debit_account_id: str | None = None,
    credit_account_id: str | None = None,
    amount_min: str | None = None,
    amount_max: str | None = None,
    voucher_status: str | None = None,
    sort_by: str | None = None,
    sort_dir: str | None = None,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ACCOUNTS_FUEL_EXPORT])),
):
    try:
        data = await AccountsService.fuel_entry_export(
            _tenant(ctx),
            _voucher_filters(
                "PAYMENT", voucher_status, date_from, date_to, search, None,
                payment_mode, None, sort_by, sort_dir,
                source_domain="FUEL_ENTRY", vehicle_id=vehicle_id,
                vehicle_number=vehicle_number, account_id=account_id,
                voucher_no=voucher_no, debit_account_id=debit_account_id,
                credit_account_id=credit_account_id, amount_min=amount_min,
                amount_max=amount_max,
            ),
            format,
        )
    except AccountsError as exc:
        _fail(exc)
    media_type = (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        if format == "excel"
        else "application/pdf"
    )
    extension = "xlsx" if format == "excel" else "pdf"
    return Response(
        content=data,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="Fuel_Entries.{extension}"'},
    )


@router.get("/cheques")
async def list_cheques(
    cheque_status: str | None = None,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ACCOUNTS_CHEQUE_RECONCILE])),
):
    return await AccountsService.list_cheques(_tenant(ctx), cheque_status)


@router.post("/cheques", status_code=201)
async def create_cheque(
    body: dict,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ACCOUNTS_CHEQUE_RECONCILE])),
):
    try:
        return await AccountsService.create_cheque(_tenant(ctx), ctx.user_id, body)
    except AccountsError as exc:
        _fail(exc)


@router.post("/cheques/{cheque_id}/transition")
async def transition_cheque(
    cheque_id: str,
    body: dict,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ACCOUNTS_CHEQUE_RECONCILE])),
):
    try:
        return await AccountsService.transition_cheque(
            _tenant(ctx), ctx.user_id, cheque_id, body.get("status"), body
        )
    except AccountsError as exc:
        _fail(exc)


@router.get("/notifications/settings")
async def notification_settings(
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ACCOUNTS_SETTINGS_MANAGE])),
):
    return await AccountsService.list_notification_settings(_tenant(ctx))


@router.post("/notifications/settings", status_code=201)
async def save_notification_setting(
    body: dict,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ACCOUNTS_SETTINGS_MANAGE])),
):
    return await AccountsService.save_notification_setting(_tenant(ctx), ctx.user_id, body)


@router.get("/notifications/history")
async def notification_history(
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ACCOUNTS_AUDIT_VIEW])),
):
    return await AccountsService.notification_history(_tenant(ctx))


@router.get("/audit")
async def audit_events(
    limit: int = 200,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ACCOUNTS_AUDIT_VIEW])),
):
    return await AccountsService.audit_events(_tenant(ctx), limit)


@router.get("/reports/{report}")
async def accounts_report(
    report: str,
    date_from: str | None = None,
    date_to: str | None = None,
    account_id: str | None = None,
    head_id: str | None = None,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ACCOUNTS_REPORT_VIEW])),
):
    return await AccountsService.report(
        _tenant(ctx),
        report,
        {"date_from": date_from, "date_to": date_to, "account_id": account_id, "head_id": head_id},
    )
