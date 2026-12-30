"""Student Expenses API - deposits, cafeteria/hostel/mess, paybacks, attendance, reports."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Response, status

from app.core.authorization import AuthContext, authorize
from app.core.rbac.permissions import Permission
from app.core.rbac.permissions import Permission
from app.modules.student_expenses.service import StudentExpensesError, StudentExpensesService

router = APIRouter(prefix="/api/v1/student-expenses", tags=["Student Expenses"])
portal_users_router = APIRouter(prefix="/api/v1/student-expenses/portal", tags=["Student Expenses Portal Users"])

_ERROR_STATUS: dict[str, int] = {}
for _code in (
    "DEPOSIT_NOT_FOUND", "TRANSACTION_NOT_FOUND", "PAYBACK_NOT_FOUND", "CATEGORY_NOT_FOUND",
    "STUDENT_NOT_FOUND", "ACCOUNT_NOT_FOUND", "ITEM_NOT_FOUND", "PORTAL_USER_NOT_FOUND",
):
    _ERROR_STATUS[_code] = status.HTTP_404_NOT_FOUND
for _code in (
    "DUPLICATE_RECEIPT_NUMBER", "DUPLICATE_CATEGORY_CODE", "CATEGORY_IN_USE",
    "DEPOSIT_ALREADY_CANCELLED", "DEPOSIT_ALREADY_REFUNDED", "TRANSACTION_ALREADY_CANCELLED",
    "PAYBACK_NOT_PENDING", "PAYBACK_NOT_APPROVED", "REFUND_EXCEEDS_BALANCE",
    "STUDENT_NOT_REGISTERED_FOR_MESS", "MEAL_NOT_ENABLED_FOR_STUDENT", "PORTAL_USER_EMAIL_EXISTS",
):
    _ERROR_STATUS[_code] = status.HTTP_409_CONFLICT
for _code in (
    "INVALID_AMOUNT", "INVALID_DATE", "INVALID_DATE_RANGE", "INVALID_QUANTITY", "INVALID_RATE",
    "INVALID_TRANSACTION_TYPE", "INVALID_MEAL_SESSION", "INVALID_ATTENDANCE_STATUS",
    "INVALID_ATTENDANCE_SOURCE", "INVALID_DEPOSIT_TYPE", "INVALID_CATEGORY_KIND",
    "STUDENT_REQUIRED", "ITEM_NAME_REQUIRED", "CATEGORY_CODE_NAME_REQUIRED",
    "PAYBACK_REASON_REQUIRED", "SCAN_IDENTIFIER_REQUIRED", "MARKS_REQUIRED", "PORTAL_USER_NAME_EMAIL_REQUIRED",
):
    _ERROR_STATUS[_code] = status.HTTP_422_UNPROCESSABLE_ENTITY


def _fail(exc: StudentExpensesError) -> None:
    raise HTTPException(
        status_code=_ERROR_STATUS.get(str(exc), status.HTTP_400_BAD_REQUEST),
        detail={"error_code": str(exc)},
    )


def _tenant(ctx: AuthContext) -> str:
    if not ctx.institution_id:
        raise HTTPException(status_code=403, detail={"error_code": "TENANT_REQUIRED"})
    return ctx.institution_id


def _filters(
    date_from: str | None = None, date_to: str | None = None, student_id: str | None = None,
    search: str | None = None, status_filter: str | None = None, payment_mode: str | None = None,
    document_type: str | None = None, page: int = 1, page_size: int = 25,
) -> dict:
    return {
        "date_from": date_from, "date_to": date_to, "student_id": student_id, "search": search,
        "status": status_filter, "payment_mode": payment_mode, "document_type": document_type,
        "page": page, "page_size": page_size,
    }


def _pdf(content: bytes, filename: str) -> Response:
    return Response(content=content, media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


def _excel(content: bytes, filename: str) -> Response:
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# ── config / categories ──────────────────────────────────────────────────────
@router.get("/config")
async def config(ctx: AuthContext = Depends(authorize(permissions=[Permission.STUDENT_EXPENSES_VIEW]))):
    try:
        return await StudentExpensesService.config(_tenant(ctx))
    except StudentExpensesError as exc:
        _fail(exc)


@router.post("/categories", status_code=201)
async def create_category(body: dict, ctx: AuthContext = Depends(authorize(permissions=[Permission.STUDENT_EXPENSES_MANAGE]))):
    try:
        return await StudentExpensesService.create_category(_tenant(ctx), ctx.user_id, body)
    except StudentExpensesError as exc:
        _fail(exc)


@router.put("/categories/{category_id}")
async def update_category(category_id: str, body: dict, ctx: AuthContext = Depends(authorize(permissions=[Permission.STUDENT_EXPENSES_MANAGE]))):
    try:
        return await StudentExpensesService.update_category(_tenant(ctx), ctx.user_id, category_id, body)
    except StudentExpensesError as exc:
        _fail(exc)


@router.delete("/categories/{category_id}")
async def delete_category(category_id: str, ctx: AuthContext = Depends(authorize(permissions=[Permission.STUDENT_EXPENSES_MANAGE]))):
    try:
        return await StudentExpensesService.delete_category(_tenant(ctx), ctx.user_id, category_id)
    except StudentExpensesError as exc:
        _fail(exc)


# ── dashboard / students ─────────────────────────────────────────────────────
@router.get("/dashboard")
async def dashboard(
    date_from: str | None = None, date_to: str | None = None,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.STUDENT_EXPENSES_VIEW])),
):
    try:
        return await StudentExpensesService.dashboard(_tenant(ctx), {"date_from": date_from, "date_to": date_to})
    except StudentExpensesError as exc:
        _fail(exc)


@router.get("/students")
async def list_students(
    search: str | None = None, department: str | None = None, hostel_status: str | None = None,
    expense_category: str | None = None, page: int = 1, page_size: int = 25,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.STUDENT_EXPENSES_VIEW])),
):
    try:
        return await StudentExpensesService.list_students(_tenant(ctx), {
            "search": search, "department": department, "hostel_status": hostel_status,
            "expense_category": expense_category, "page": page, "page_size": page_size,
        })
    except StudentExpensesError as exc:
        _fail(exc)


@router.get("/students/{student_id}")
async def student_profile(student_id: str, ctx: AuthContext = Depends(authorize(permissions=[Permission.STUDENT_EXPENSES_VIEW]))):
    try:
        return await StudentExpensesService.student_profile(_tenant(ctx), student_id)
    except StudentExpensesError as exc:
        _fail(exc)


# ── deposits ─────────────────────────────────────────────────────────────────
@router.get("/deposits")
async def list_deposits(
    date_from: str | None = None, date_to: str | None = None, student_id: str | None = None,
    search: str | None = None, status_filter: str | None = None, payment_mode: str | None = None,
    page: int = 1, page_size: int = 25,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.STUDENT_EXPENSES_VIEW])),
):
    try:
        return await StudentExpensesService.list_deposits(_tenant(ctx), _filters(
            date_from, date_to, student_id, search, status_filter, payment_mode, None, page, page_size))
    except StudentExpensesError as exc:
        _fail(exc)


@router.post("/deposits", status_code=201)
async def create_deposit(body: dict, ctx: AuthContext = Depends(authorize(permissions=[Permission.STUDENT_EXPENSES_DEPOSIT]))):
    try:
        return await StudentExpensesService.create_deposit(_tenant(ctx), ctx.user_id, body)
    except StudentExpensesError as exc:
        _fail(exc)


@router.get("/deposits/{deposit_id}")
async def deposit_detail(deposit_id: str, ctx: AuthContext = Depends(authorize(permissions=[Permission.STUDENT_EXPENSES_VIEW]))):
    try:
        return await StudentExpensesService.deposit_detail(_tenant(ctx), deposit_id)
    except StudentExpensesError as exc:
        _fail(exc)


@router.post("/deposits/{deposit_id}/cancel")
async def cancel_deposit(deposit_id: str, body: dict, ctx: AuthContext = Depends(authorize(permissions=[Permission.STUDENT_EXPENSES_DEPOSIT]))):
    try:
        return await StudentExpensesService.cancel_deposit(_tenant(ctx), ctx.user_id, deposit_id, body.get("reason"))
    except StudentExpensesError as exc:
        _fail(exc)


@router.get("/deposits/{deposit_id}/receipt-pdf")
async def deposit_receipt_pdf(deposit_id: str, ctx: AuthContext = Depends(authorize(permissions=[Permission.STUDENT_EXPENSES_VIEW]))):
    try:
        content = await StudentExpensesService.deposit_receipt_pdf(_tenant(ctx), deposit_id)
        return _pdf(content, f"deposit-{deposit_id}.pdf")
    except StudentExpensesError as exc:
        _fail(exc)


@router.get("/deposits/export/excel")
async def deposits_excel(
    date_from: str | None = None, date_to: str | None = None, student_id: str | None = None,
    search: str | None = None, status_filter: str | None = None, payment_mode: str | None = None,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.STUDENT_EXPENSES_REPORT_EXPORT])),
):
    try:
        content = await StudentExpensesService.listing_excel(_tenant(ctx), "deposits", _filters(
            date_from, date_to, student_id, search, status_filter, payment_mode))
        return _excel(content, "student-deposits.xlsx")
    except StudentExpensesError as exc:
        _fail(exc)


@router.get("/deposits/export/pdf")
async def deposits_pdf(
    date_from: str | None = None, date_to: str | None = None, student_id: str | None = None,
    search: str | None = None, status_filter: str | None = None, payment_mode: str | None = None,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.STUDENT_EXPENSES_REPORT_EXPORT])),
):
    try:
        content = await StudentExpensesService.listing_pdf(_tenant(ctx), "deposits", _filters(
            date_from, date_to, student_id, search, status_filter, payment_mode))
        return _pdf(content, "student-deposits.pdf")
    except StudentExpensesError as exc:
        _fail(exc)


# ── expense transactions (cafeteria / hostel / mess) ─────────────────────────
@router.get("/transactions")
async def list_transactions(
    document_type: str | None = None, date_from: str | None = None, date_to: str | None = None,
    student_id: str | None = None, search: str | None = None, status_filter: str | None = None,
    payment_mode: str | None = None, page: int = 1, page_size: int = 25,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.STUDENT_EXPENSES_VIEW])),
):
    try:
        return await StudentExpensesService.list_transactions(_tenant(ctx), _filters(
            date_from, date_to, student_id, search, status_filter, payment_mode, document_type, page, page_size))
    except StudentExpensesError as exc:
        _fail(exc)


@router.post("/transactions", status_code=201)
async def create_transaction(body: dict, ctx: AuthContext = Depends(authorize(permissions=[Permission.STUDENT_EXPENSES_MANAGE]))):
    try:
        return await StudentExpensesService.create_transaction(_tenant(ctx), ctx.user_id, body)
    except StudentExpensesError as exc:
        _fail(exc)


@router.get("/transactions/{txn_id}")
async def transaction_detail(txn_id: str, ctx: AuthContext = Depends(authorize(permissions=[Permission.STUDENT_EXPENSES_VIEW]))):
    try:
        return await StudentExpensesService.transaction_detail(_tenant(ctx), txn_id)
    except StudentExpensesError as exc:
        _fail(exc)


@router.post("/transactions/{txn_id}/cancel")
async def cancel_transaction(txn_id: str, body: dict, ctx: AuthContext = Depends(authorize(permissions=[Permission.STUDENT_EXPENSES_MANAGE]))):
    try:
        return await StudentExpensesService.cancel_transaction(_tenant(ctx), ctx.user_id, txn_id, body.get("reason"))
    except StudentExpensesError as exc:
        _fail(exc)


@router.get("/transactions/{txn_id}/receipt-pdf")
async def transaction_receipt_pdf(txn_id: str, ctx: AuthContext = Depends(authorize(permissions=[Permission.STUDENT_EXPENSES_VIEW]))):
    try:
        content = await StudentExpensesService.transaction_receipt_pdf(_tenant(ctx), txn_id)
        return _pdf(content, f"transaction-{txn_id}.pdf")
    except StudentExpensesError as exc:
        _fail(exc)


@router.get("/transactions/export/excel")
async def transactions_excel(
    document_type: str | None = None, date_from: str | None = None, date_to: str | None = None,
    student_id: str | None = None, search: str | None = None, status_filter: str | None = None,
    payment_mode: str | None = None,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.STUDENT_EXPENSES_REPORT_EXPORT])),
):
    try:
        content = await StudentExpensesService.listing_excel(_tenant(ctx), "transactions", _filters(
            date_from, date_to, student_id, search, status_filter, payment_mode, document_type))
        return _excel(content, "student-expense-transactions.xlsx")
    except StudentExpensesError as exc:
        _fail(exc)


@router.get("/transactions/export/pdf")
async def transactions_pdf(
    document_type: str | None = None, date_from: str | None = None, date_to: str | None = None,
    student_id: str | None = None, search: str | None = None, status_filter: str | None = None,
    payment_mode: str | None = None,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.STUDENT_EXPENSES_REPORT_EXPORT])),
):
    try:
        content = await StudentExpensesService.listing_pdf(_tenant(ctx), "transactions", _filters(
            date_from, date_to, student_id, search, status_filter, payment_mode, document_type))
        return _pdf(content, "student-expense-transactions.pdf")
    except StudentExpensesError as exc:
        _fail(exc)


# ── paybacks ─────────────────────────────────────────────────────────────────
@router.get("/paybacks")
async def list_paybacks(
    date_from: str | None = None, date_to: str | None = None, student_id: str | None = None,
    search: str | None = None, status_filter: str | None = None, page: int = 1, page_size: int = 25,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.STUDENT_EXPENSES_VIEW])),
):
    try:
        return await StudentExpensesService.list_paybacks(_tenant(ctx), _filters(
            date_from, date_to, student_id, search, status_filter, None, None, page, page_size))
    except StudentExpensesError as exc:
        _fail(exc)


@router.post("/paybacks", status_code=201)
async def create_payback(body: dict, ctx: AuthContext = Depends(authorize(permissions=[Permission.STUDENT_EXPENSES_MANAGE]))):
    try:
        return await StudentExpensesService.create_payback(_tenant(ctx), ctx.user_id, body)
    except StudentExpensesError as exc:
        _fail(exc)


@router.get("/paybacks/{payback_id}")
async def payback_detail(payback_id: str, ctx: AuthContext = Depends(authorize(permissions=[Permission.STUDENT_EXPENSES_VIEW]))):
    try:
        return await StudentExpensesService.payback_detail(_tenant(ctx), payback_id)
    except StudentExpensesError as exc:
        _fail(exc)


@router.post("/paybacks/{payback_id}/approve")
async def approve_payback(payback_id: str, body: dict, ctx: AuthContext = Depends(authorize(permissions=[Permission.STUDENT_EXPENSES_PAYBACK_APPROVE]))):
    try:
        return await StudentExpensesService.approve_payback(_tenant(ctx), ctx.user_id, payback_id, bool(body.get("approve", True)))
    except StudentExpensesError as exc:
        _fail(exc)


@router.post("/paybacks/{payback_id}/pay")
async def pay_payback(payback_id: str, body: dict, ctx: AuthContext = Depends(authorize(permissions=[Permission.STUDENT_EXPENSES_PAYBACK_APPROVE]))):
    try:
        return await StudentExpensesService.pay_payback(_tenant(ctx), ctx.user_id, payback_id)
    except StudentExpensesError as exc:
        _fail(exc)


@router.get("/paybacks/{payback_id}/receipt-pdf")
async def payback_receipt_pdf(payback_id: str, ctx: AuthContext = Depends(authorize(permissions=[Permission.STUDENT_EXPENSES_VIEW]))):
    try:
        content = await StudentExpensesService.payback_receipt_pdf(_tenant(ctx), payback_id)
        return _pdf(content, f"payback-{payback_id}.pdf")
    except StudentExpensesError as exc:
        _fail(exc)


@router.get("/paybacks/export/excel")
async def paybacks_excel(
    date_from: str | None = None, date_to: str | None = None, student_id: str | None = None,
    search: str | None = None, status_filter: str | None = None,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.STUDENT_EXPENSES_REPORT_EXPORT])),
):
    try:
        content = await StudentExpensesService.listing_excel(_tenant(ctx), "paybacks", _filters(
            date_from, date_to, student_id, search, status_filter))
        return _excel(content, "student-paybacks.xlsx")
    except StudentExpensesError as exc:
        _fail(exc)


@router.get("/paybacks/export/pdf")
async def paybacks_pdf(
    date_from: str | None = None, date_to: str | None = None, student_id: str | None = None,
    search: str | None = None, status_filter: str | None = None,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.STUDENT_EXPENSES_REPORT_EXPORT])),
):
    try:
        content = await StudentExpensesService.listing_pdf(_tenant(ctx), "paybacks", _filters(
            date_from, date_to, student_id, search, status_filter))
        return _pdf(content, "student-paybacks.pdf")
    except StudentExpensesError as exc:
        _fail(exc)


# ── mess attendance ──────────────────────────────────────────────────────────
@router.get("/mess-attendance")
async def mess_attendance_roster(
    date: str | None = None, meal_session: str | None = None, hostel_id: str | None = None,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.STUDENT_EXPENSES_ATTENDANCE])),
):
    try:
        return await StudentExpensesService.mess_attendance_roster(_tenant(ctx), {
            "date": date, "meal_session": meal_session, "hostel_id": hostel_id})
    except StudentExpensesError as exc:
        _fail(exc)


@router.post("/mess-attendance/mark")
async def mark_mess_attendance(body: dict, ctx: AuthContext = Depends(authorize(permissions=[Permission.STUDENT_EXPENSES_ATTENDANCE]))):
    try:
        return await StudentExpensesService.mark_mess_attendance(_tenant(ctx), ctx.user_id, body)
    except StudentExpensesError as exc:
        _fail(exc)


@router.post("/mess-attendance/bulk")
async def bulk_mess_attendance(body: dict, ctx: AuthContext = Depends(authorize(permissions=[Permission.STUDENT_EXPENSES_ATTENDANCE]))):
    try:
        return await StudentExpensesService.bulk_mess_attendance(_tenant(ctx), ctx.user_id, body)
    except StudentExpensesError as exc:
        _fail(exc)


@router.post("/mess-attendance/scan")
async def scan_mess_attendance(body: dict, ctx: AuthContext = Depends(authorize(permissions=[Permission.STUDENT_EXPENSES_ATTENDANCE]))):
    try:
        return await StudentExpensesService.scan_mess_attendance(_tenant(ctx), ctx.user_id, body)
    except StudentExpensesError as exc:
        _fail(exc)


# ── portal users (Super Admin / tenant admin provisioning) ─────────────────
def _portal_tenant(ctx: AuthContext, institution_id: str | None) -> str:
    from app.core.tenancy.context import get_tenant_context

    tctx = get_tenant_context()
    is_platform = (
        ctx.institution_id is None
        and ctx.role == "super_admin"
        and tctx is not None
        and tctx.status == "platform"
    )
    if is_platform:
        if not institution_id:
            raise HTTPException(status_code=422, detail={"error_code": "INSTITUTION_REQUIRED"})
        return institution_id
    tenant = _tenant(ctx)
    if institution_id and institution_id != tenant:
        raise HTTPException(status_code=403, detail={"error_code": "TENANT_MISMATCH"})
    if Permission.STUDENT_EXPENSES_MANAGE not in ctx.permissions:
        raise HTTPException(status_code=403, detail={"error_code": "PORTAL_ADMIN_REQUIRED"})
    return tenant


@portal_users_router.get("/users")
async def list_portal_users(
    institution_id: str | None = None,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.STUDENT_EXPENSES_MANAGE])),
):
    try:
        return await StudentExpensesService.list_portal_users(_portal_tenant(ctx, institution_id))
    except StudentExpensesError as exc:
        _fail(exc)


@portal_users_router.post("/users", status_code=201)
async def create_portal_user(
    body: dict,
    institution_id: str | None = None,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.STUDENT_EXPENSES_MANAGE])),
):
    try:
        tenant_id = _portal_tenant(ctx, institution_id or body.get("institution_id"))
        return await StudentExpensesService.create_portal_user(tenant_id, ctx.user_id, body)
    except StudentExpensesError as exc:
        _fail(exc)


@portal_users_router.post("/users/{user_id}/activate")
async def activate_portal_user(
    user_id: str,
    body: dict,
    institution_id: str | None = None,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.STUDENT_EXPENSES_MANAGE])),
):
    try:
        tenant_id = _portal_tenant(ctx, institution_id or body.get("institution_id"))
        return await StudentExpensesService.set_portal_user_active(tenant_id, ctx.user_id, user_id, True)
    except StudentExpensesError as exc:
        _fail(exc)


@portal_users_router.post("/users/{user_id}/deactivate")
async def deactivate_portal_user(
    user_id: str,
    body: dict,
    institution_id: str | None = None,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.STUDENT_EXPENSES_MANAGE])),
):
    try:
        tenant_id = _portal_tenant(ctx, institution_id or body.get("institution_id"))
        return await StudentExpensesService.set_portal_user_active(tenant_id, ctx.user_id, user_id, False)
    except StudentExpensesError as exc:
        _fail(exc)


@portal_users_router.post("/users/{user_id}/reset-link")
async def portal_user_reset_link(
    user_id: str,
    body: dict,
    institution_id: str | None = None,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.STUDENT_EXPENSES_MANAGE])),
):
    try:
        tenant_id = _portal_tenant(ctx, institution_id or body.get("institution_id"))
        return await StudentExpensesService.portal_user_reset_link(tenant_id, ctx.user_id, user_id)
    except StudentExpensesError as exc:
        _fail(exc)


# ── reports ──────────────────────────────────────────────────────────────────
@router.get("/reports/{report_type}")
async def report(
    report_type: str, date_from: str | None = None, date_to: str | None = None, student_id: str | None = None,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.STUDENT_EXPENSES_REPORT_VIEW])),
):
    try:
        return await StudentExpensesService.report(_tenant(ctx), report_type, {
            "date_from": date_from, "date_to": date_to, "student_id": student_id})
    except StudentExpensesError as exc:
        _fail(exc)


@router.get("/reports/{report_type}/export/excel")
async def report_excel(
    report_type: str, date_from: str | None = None, date_to: str | None = None, student_id: str | None = None,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.STUDENT_EXPENSES_REPORT_EXPORT])),
):
    try:
        content = await StudentExpensesService.report_excel(_tenant(ctx), report_type, {
            "date_from": date_from, "date_to": date_to, "student_id": student_id})
        return _excel(content, f"student-expenses-{report_type}.xlsx")
    except StudentExpensesError as exc:
        _fail(exc)


@router.get("/reports/{report_type}/export/pdf")
async def report_pdf(
    report_type: str, date_from: str | None = None, date_to: str | None = None, student_id: str | None = None,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.STUDENT_EXPENSES_REPORT_EXPORT])),
):
    try:
        content = await StudentExpensesService.report_pdf(_tenant(ctx), report_type, {
            "date_from": date_from, "date_to": date_to, "student_id": student_id})
        return _pdf(content, f"student-expenses-{report_type}.pdf")
    except StudentExpensesError as exc:
        _fail(exc)
