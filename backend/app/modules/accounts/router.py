"""Accounts API. Every route is capability-gated and tenant-scoped."""

from fastapi import APIRouter, Depends, HTTPException, status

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
    "INVALID_AMOUNT": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "INVALID_DATE": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "DUPLICATE_FUEL_ENTRY": status.HTTP_409_CONFLICT,
    "DUPLICATE_CHEQUE": status.HTTP_409_CONFLICT,
    "DUPLICATE_HEAD_CODE": status.HTTP_409_CONFLICT,
    "DUPLICATE_ACCOUNT_CODE": status.HTTP_409_CONFLICT,
    "DUPLICATE_VEHICLE": status.HTTP_409_CONFLICT,
    "VOUCHER_ALREADY_CANCELLED": status.HTTP_409_CONFLICT,
    "VOUCHER_NOT_APPROVABLE": status.HTTP_409_CONFLICT,
    "VOUCHER_NOT_POSTABLE": status.HTTP_409_CONFLICT,
    "CHEQUE_STATE_UNCHANGED": status.HTTP_409_CONFLICT,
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
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ACCOUNTS_DASHBOARD_VIEW])),
):
    return await AccountsService.dashboard(_tenant(ctx))


@router.get("/vouchers")
async def list_vouchers(
    voucher_type: str | None = None,
    voucher_status: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    search: str | None = None,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ACCOUNTS_VOUCHER_CREATE])),
):
    return await AccountsService.list_vouchers(
        _tenant(ctx),
        {"voucher_type": voucher_type, "status": voucher_status, "date_from": date_from,
         "date_to": date_to, "search": search},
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


@router.get("/vouchers/{voucher_id}")
async def get_voucher(
    voucher_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ACCOUNTS_VOUCHER_CREATE])),
):
    try:
        return await AccountsService.get_voucher(_tenant(ctx), voucher_id)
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
