from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile, status
from fastapi.responses import Response, StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.authorization import authorize
from app.core.database import get_db
from app.core.limiter import get_ip_key, limiter
from app.core.rbac.permissions import Permission
from app.core.tenancy.context import get_tenant_context
from app.schemas.employee_schema import (
    EmployeeActionRequest,
    EmployeeCreate,
    EmployeeListOut,
    EmployeeOut,
    EmployeePhoneOtpSendRequest,
    EmployeePhoneOtpVerifyRequest,
    EmployeeStatsOut,
    EmployeeUpdate,
    OnboardingQuestionCreate,
    OnboardingQuestionOut,
    OnboardingQuestionUpdate,
)
from app.services.employee_service import EmployeeService
from app.services.guardian_otp import GuardianOtpService, OtpDeliveryError, OtpError

router = APIRouter(prefix="/api/v1/employees", tags=["Employees"])
service = EmployeeService()


def _actor(req: Request) -> str | None:
    u = getattr(getattr(req, "state", None), "user", None)
    uid = getattr(u, "id", None) if u else None
    if uid:
        return uid
    ctx = get_tenant_context()
    return ctx.user_id if ctx else None


async def _manager_names(db: AsyncSession, user_ids: set[str]) -> dict[str, str]:
    """Resolve reporting-manager display names in one tenant-scoped query (D8)."""
    if not user_ids:
        return {}
    from sqlalchemy import select

    from app.core.tenancy.repository import scope_select
    from app.models.user import User

    rows = (await db.execute(scope_select(select(User.id, User.name), User).where(User.id.in_(user_ids)))).all()
    return dict(rows)


async def _out(db: AsyncSession, row) -> dict:
    """EmployeeOut dict enriched with reporting_manager_name (D8)."""
    out = service.to_out(row)
    mgr_id = getattr(row, "reporting_manager_user_id", None)
    if mgr_id:
        names = await _manager_names(db, {mgr_id})
        out["reporting_manager_name"] = names.get(mgr_id)
    return out


@router.post("", response_model=EmployeeOut, dependencies=[Depends(authorize(permissions=[Permission.EMPLOYEE_CREATE]))])
async def create_employee(payload: EmployeeCreate, request: Request, db: AsyncSession = Depends(get_db)):
    # Concurrent creates can race on count-based code generation; the DB
    # unique constraints (institution_id, employee_code/email) are the
    # backstop. Retry with a freshly computed code/email on conflict
    # instead of surfacing a 500 to the operator.
    import asyncio

    from sqlalchemy.exc import IntegrityError

    last_exc: Exception | None = None
    for _attempt in range(10):
        try:
            row = await service.create(db, payload.model_dump(exclude_unset=True), actor_id=_actor(request))
            await db.commit()
            await db.refresh(row)
            return await _out(db, row)
        except IntegrityError as exc:
            last_exc = exc
            await db.rollback()
            await asyncio.sleep(0.05 * (_attempt + 1))
    raise HTTPException(status_code=409, detail="Could not allocate a unique employee identity; please retry") from last_exc


@router.get("", response_model=EmployeeListOut, dependencies=[Depends(authorize(permissions=[Permission.EMPLOYEE_VIEW]))])
async def list_employees(
    q: str | None = None,
    status: str | None = None,
    onboarding_status: str | None = None,
    department_id: str | None = None,
    branch: str | None = None,
    branch_group: str | None = None,
    designation: str | None = None,
    hierarchy: str | None = None,
    employment_type: str | None = None,
    employee_category: str | None = None,
    joined_from: date | None = None,
    joined_to: date | None = None,
    active: bool | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
):
    rows, total = await service.list(
        db, q=q, status=status, department_id=department_id, active=active,
        page=page, page_size=page_size, onboarding_status=onboarding_status,
        branch=branch, branch_group=branch_group, designation=designation,
        hierarchy=hierarchy, employment_type=employment_type, employee_category=employee_category,
        joined_from=joined_from, joined_to=joined_to,
    )
    _names = await _manager_names(db, {r.reporting_manager_user_id for r in rows if r.reporting_manager_user_id})
    return {"items": [{**service.to_out(r), "reporting_manager_name": _names.get(r.reporting_manager_user_id)} for r in rows], "total": total, "page": page, "page_size": page_size}


@router.get("/onboarding-questions", response_model=list[OnboardingQuestionOut], dependencies=[Depends(authorize(permissions=[Permission.EMPLOYEE_VIEW]))])
async def list_onboarding_questions(db: AsyncSession = Depends(get_db)):
    return await service.list_questions(db)


@router.post("/onboarding-questions", response_model=OnboardingQuestionOut, dependencies=[Depends(authorize(permissions=[Permission.EMPLOYEE_UPDATE]))])
async def create_onboarding_question(payload: OnboardingQuestionCreate, request: Request, db: AsyncSession = Depends(get_db)):
    row = await service.create_question(
        db, label=payload.label, category=payload.category, response_type=payload.response_type,
        options=payload.options, required=payload.required, sort_order=payload.sort_order,
        actor_id=_actor(request),
    )
    await db.commit()
    await db.refresh(row)
    return row


@router.post("/onboarding-questions/starter", response_model=list[OnboardingQuestionOut], dependencies=[Depends(authorize(permissions=[Permission.EMPLOYEE_UPDATE]))])
async def load_starter_onboarding_questions(request: Request, db: AsyncSession = Depends(get_db)):
    rows = await service.load_starter_questions(db, actor_id=_actor(request))
    await db.commit()
    return rows


@router.patch("/onboarding-questions/{question_id}", response_model=OnboardingQuestionOut, dependencies=[Depends(authorize(permissions=[Permission.EMPLOYEE_UPDATE]))])
async def update_onboarding_question(question_id: str, payload: OnboardingQuestionUpdate, request: Request, db: AsyncSession = Depends(get_db)):
    row = await service.set_question_active(db, question_id, is_active=bool(payload.is_active) if payload.is_active is not None else True, actor_id=_actor(request)) if payload.is_active is not None else None
    if row is None:
        raise HTTPException(status_code=422, detail="Nothing to update")
    await db.commit()
    await db.refresh(row)
    return row


@router.post("/phone-otp/send", dependencies=[Depends(authorize(permissions=[Permission.EMPLOYEE_CREATE]))])
async def send_employee_phone_otp(body: EmployeePhoneOtpSendRequest, request: Request, db: AsyncSession = Depends(get_db)):
    """Send a WhatsApp OTP to an employee mobile (Enroll wizard verification).

    Mirrors POST /admissions/guardian-otp/send (New Admission wizard).
    delivery_status="accepted" means the gateway accepted the send; it is
    NOT a delivery confirmation.
    """
    try:
        result = await GuardianOtpService.send_employee_phone_otp(
            db, phone=body.phone, employee_name=body.employee_name, actor_id=_actor(request)
        )
    except OtpDeliveryError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    except OtpError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    await db.commit()
    return result


@router.post("/phone-otp/verify", dependencies=[Depends(authorize(permissions=[Permission.EMPLOYEE_CREATE]))])
async def verify_employee_phone_otp(body: EmployeePhoneOtpVerifyRequest, request: Request, db: AsyncSession = Depends(get_db)):
    """Verify an employee-phone OTP code (attempts persist on failure)."""
    try:
        result = await GuardianOtpService.verify_employee_phone_otp(
            db, phone=body.phone, code=body.code, actor_id=_actor(request)
        )
    except OtpError as exc:
        await db.commit()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    await db.commit()
    return result


@router.get("/stats", response_model=EmployeeStatsOut, dependencies=[Depends(authorize(permissions=[Permission.EMPLOYEE_VIEW]))])
async def employee_stats(db: AsyncSession = Depends(get_db)):
    return await service.stats(db)


@router.get("/export", dependencies=[Depends(authorize(permissions=[Permission.EMPLOYEE_REPORT_EXPORT]))])
async def export_employees(
    q: str | None = None,
    status: str | None = None,
    onboarding_status: str | None = None,
    department_id: str | None = None,
    branch: str | None = None,
    designation: str | None = None,
    employment_type: str | None = None,
    employee_category: str | None = None,
    joined_from: date | None = None,
    joined_to: date | None = None,
    active: bool | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
):
    """Filtered employee directory export as CSV (Phase 6). Mobile is masked.

    Streams page-by-page (100 rows per query) instead of materialising the
    whole directory in memory (D7).
    """
    import csv
    import io

    filters = {
        "q": q, "status": status, "department_id": department_id, "active": active,
        "onboarding_status": onboarding_status, "branch": branch, "designation": designation,
        "employment_type": employment_type, "employee_category": employee_category,
        "joined_from": joined_from, "joined_to": joined_to,
    }
    header = ["employee_code", "display_name", "official_email", "personal_email", "mobile_masked", "department_id", "designation", "branch", "employee_category", "employment_type", "system_role", "status", "onboarding_status", "date_of_joining", "mobile_verified"]

    async def _chunks():
        # UTF-8 BOM for spreadsheet compatibility (Excel etc.)
        yield "\ufeff"
        buf = io.StringIO()
        csv.writer(buf).writerow(header)
        yield buf.getvalue()
        page = 1
        while True:
            rows, total = await service.list(db, page=page, page_size=100, **filters)
            if not rows:
                break
            buf = io.StringIO()
            writer = csv.writer(buf)
            for r in rows:
                o = service.to_out(r)
                writer.writerow([
                    o.get("employee_code"), o.get("display_name"), o.get("official_email"), o.get("personal_email"),
                    o.get("mobile_masked"), o.get("department_id"), o.get("designation"), o.get("branch"),
                    o.get("employee_category"), o.get("employment_type"), o.get("system_role"), o.get("status"),
                    o.get("onboarding_status"), o.get("date_of_joining"), "yes" if o.get("mobile_verified_at") else "no",
                ])
            yield buf.getvalue()
            if page * 100 >= total:
                break
            page += 1

    return StreamingResponse(_chunks(), media_type="text/csv", headers={"Content-Disposition": 'attachment; filename="employees.csv"'})


@router.get("/masters", dependencies=[Depends(authorize(permissions=[Permission.EMPLOYEE_VIEW]))])
async def list_employee_masters(kind: str | None = None, active_only: bool = False, db: AsyncSession = Depends(get_db)):
    rows = await service.list_master_options(db, kind=kind, active_only=active_only)
    return [{"id": r.id, "kind": r.kind, "value": r.value, "sort_order": r.sort_order, "is_active": r.is_active} for r in rows]


@router.post("/masters", dependencies=[Depends(authorize(permissions=[Permission.EMPLOYEE_UPDATE]))])
async def create_employee_master(payload: dict, request: Request, db: AsyncSession = Depends(get_db)):
    row = await service.create_master_option(db, kind=str(payload.get("kind") or ""), value=str(payload.get("value") or ""), sort_order=int(payload.get("sort_order") or 0), actor_id=_actor(request))
    await db.commit()
    return {"id": row.id, "kind": row.kind, "value": row.value, "sort_order": row.sort_order, "is_active": row.is_active}


@router.post("/masters/seed-defaults", dependencies=[Depends(authorize(permissions=[Permission.EMPLOYEE_UPDATE]))])
async def seed_employee_masters(request: Request, db: AsyncSession = Depends(get_db)):
    rows = await service.seed_master_defaults(db, actor_id=_actor(request))
    await db.commit()
    return {"created": len(rows)}


@router.patch("/masters/{option_id}", dependencies=[Depends(authorize(permissions=[Permission.EMPLOYEE_UPDATE]))])
async def set_employee_master_active(option_id: str, payload: dict, request: Request, db: AsyncSession = Depends(get_db)):
    row = await service.set_master_option_active(db, option_id, is_active=bool(payload.get("is_active", True)), actor_id=_actor(request))
    await db.commit()
    return {"id": row.id, "kind": row.kind, "value": row.value, "sort_order": row.sort_order, "is_active": row.is_active}


@router.get("/statutory-configs", dependencies=[Depends(authorize(permissions=[Permission.EMPLOYEE_SALARY_VIEW]))])
async def list_statutory_configs(db: AsyncSession = Depends(get_db)):
    return await service.list_statutory_configs(db)


@router.get("/linkable-users", dependencies=[Depends(authorize(permissions=[Permission.EMPLOYEE_UPDATE]))])
async def list_linkable_users(q: str | None = None, db: AsyncSession = Depends(get_db)):
    """Tenant login users not yet linked to any employee (link dropdown source)."""
    return await service.list_linkable_users(db, q=q)


@router.post("/statutory-configs", dependencies=[Depends(authorize(permissions=[Permission.EMPLOYEE_SALARY_MANAGE]))])
async def upsert_statutory_config(payload: dict, request: Request, db: AsyncSession = Depends(get_db)):
    result = await service.upsert_statutory_config(db, payload or {}, actor_id=_actor(request))
    await db.commit()
    return result


@router.get("/{employee_id}", response_model=EmployeeOut, dependencies=[Depends(authorize(permissions=[Permission.EMPLOYEE_VIEW]))])
async def get_employee(employee_id: str, db: AsyncSession = Depends(get_db)):
    row = await service.get(db, employee_id)
    return await _out(db, row)


@router.get("/{employee_id}/history", dependencies=[Depends(authorize(permissions=[Permission.EMPLOYEE_VIEW]))])
async def employee_history(employee_id: str, db: AsyncSession = Depends(get_db)):
    events = await service.history(db, employee_id)
    return [
        {
            "id": e.id,
            "event_type": e.event_type,
            "effective_at": e.effective_at.isoformat() if e.effective_at else None,
            "reason": e.reason,
            "actor_id": e.actor_id,
            "before_state": e.before_state,
            "after_state": e.after_state,
            "created_at": e.created_at.isoformat() if e.created_at else None,
        }
        for e in events
    ]


@router.get("/{employee_id}/attendance-summary", dependencies=[Depends(authorize(permissions=[Permission.EMPLOYEE_ATTENDANCE_VIEW]))])
async def employee_attendance_summary(employee_id: str, from_date: date | None = None, to_date: date | None = None, db: AsyncSession = Depends(get_db)):
    return await service.attendance_summary(db, employee_id, from_date=from_date, to_date=to_date)


@router.get("/{employee_id}/salary", dependencies=[Depends(authorize(permissions=[Permission.EMPLOYEE_SALARY_VIEW]))])
async def get_employee_salary(employee_id: str, db: AsyncSession = Depends(get_db)):
    return await service.get_salary(db, employee_id)


@router.post("/{employee_id}/salary", dependencies=[Depends(authorize(permissions=[Permission.EMPLOYEE_SALARY_MANAGE]))])
async def set_employee_salary(employee_id: str, payload: dict, request: Request, db: AsyncSession = Depends(get_db)):
    result = await service.set_salary(db, employee_id, payload or {}, actor_id=_actor(request))
    await db.commit()
    return result


@router.get("/{employee_id}/documents/{key:path}", dependencies=[Depends(authorize(permissions=[Permission.EMPLOYEE_VIEW]))])
async def employee_document(employee_id: str, key: str, db: AsyncSession = Depends(get_db)):
    data, content_type = await service.download_document(db, employee_id, key)
    filename = key.rsplit("/", 1)[-1]
    return Response(
        content=data,
        media_type=content_type,
        headers={"Content-Disposition": f'inline; filename="{filename}"'},
    )


@router.patch("/{employee_id}", response_model=EmployeeOut, dependencies=[Depends(authorize(permissions=[Permission.EMPLOYEE_UPDATE]))])
async def update_employee(employee_id: str, payload: EmployeeUpdate, request: Request, db: AsyncSession = Depends(get_db)):
    row = await service.update(db, employee_id, payload.model_dump(exclude_unset=True), actor_id=_actor(request))
    await db.commit()
    await db.refresh(row)
    return await _out(db, row)


@router.post("/{employee_id}/deactivate", response_model=EmployeeOut, dependencies=[Depends(authorize(permissions=[Permission.EMPLOYEE_DEACTIVATE]))])
async def deactivate_employee(employee_id: str, payload: EmployeeActionRequest, request: Request, db: AsyncSession = Depends(get_db)):
    row = await service.set_active(db, employee_id, active=False, actor_id=_actor(request), reason=payload.reason)
    await db.commit()
    await db.refresh(row)
    return await _out(db, row)


@router.post("/{employee_id}/reactivate", response_model=EmployeeOut, dependencies=[Depends(authorize(permissions=[Permission.EMPLOYEE_REACTIVATE]))])
async def reactivate_employee(employee_id: str, payload: EmployeeActionRequest, request: Request, db: AsyncSession = Depends(get_db)):
    row = await service.set_active(db, employee_id, active=True, actor_id=_actor(request), reason=payload.reason)
    await db.commit()
    await db.refresh(row)
    return await _out(db, row)


@router.post("/{employee_id}/link-user", response_model=EmployeeOut, dependencies=[Depends(authorize(permissions=[Permission.EMPLOYEE_UPDATE]))])
async def link_employee_user(employee_id: str, payload: dict, request: Request, db: AsyncSession = Depends(get_db)):
    row = await service.link_user(db, employee_id, str((payload or {}).get("user_id") or ""), actor_id=_actor(request))
    await db.commit()
    await db.refresh(row)
    return await _out(db, row)


@router.post("/{employee_id}/unlink-user", response_model=EmployeeOut, dependencies=[Depends(authorize(permissions=[Permission.EMPLOYEE_UPDATE]))])
async def unlink_employee_user(employee_id: str, request: Request, db: AsyncSession = Depends(get_db)):
    row = await service.unlink_user(db, employee_id, actor_id=_actor(request))
    await db.commit()
    await db.refresh(row)
    return await _out(db, row)


@router.post("/{employee_id}/onboarding/approve", response_model=EmployeeOut, dependencies=[Depends(authorize(permissions=[Permission.EMPLOYEE_ONBOARDING_APPROVE]))])
async def approve_employee_onboarding(employee_id: str, request: Request, db: AsyncSession = Depends(get_db)):
    row = await service.review_onboarding(db, employee_id, approve=True, actor_id=_actor(request), reason=None)
    await db.commit()
    await db.refresh(row)
    return await _out(db, row)


@router.post("/{employee_id}/onboarding/reject", response_model=EmployeeOut, dependencies=[Depends(authorize(permissions=[Permission.EMPLOYEE_ONBOARDING_REVIEW]))])
async def reject_employee_onboarding(employee_id: str, payload: EmployeeActionRequest, request: Request, db: AsyncSession = Depends(get_db)):
    row = await service.review_onboarding(db, employee_id, approve=False, actor_id=_actor(request), reason=payload.reason)
    await db.commit()
    await db.refresh(row)
    return await _out(db, row)


@router.post("/{employee_id}/onboarding/assisted-verify", response_model=EmployeeOut, dependencies=[Depends(authorize(permissions=[Permission.EMPLOYEE_ONBOARDING_APPROVE]))])
async def assisted_verify_employee(employee_id: str, payload: EmployeeActionRequest, request: Request, db: AsyncSession = Depends(get_db)):
    """Admin-assisted identity verification for employees without WhatsApp.

    The administrator attests they verified the employee's identity in
    person; the stamp records their actor id (distinct from self-serve OTP).
    """
    row = await service.assisted_verify(db, employee_id, actor_id=_actor(request), reason=payload.reason)
    await db.commit()
    await db.refresh(row)
    return await _out(db, row)


@router.post("/{employee_id}/onboarding/link", dependencies=[Depends(authorize(permissions=[Permission.EMPLOYEE_ONBOARDING_INVITE]))])
async def create_employee_onboarding_link(employee_id: str, request: Request, db: AsyncSession = Depends(get_db)):
    """Mint a shareable public onboarding link (link version of onboarding).

    The link is automatically sent to the employee's verified mobile number
    on WhatsApp when configured (best-effort; see whatsapp_status in the
    response) — the admin can still copy/share the URL manually. Already-
    issued links keep working.
    """
    result = await service.create_onboarding_invitation(db, employee_id, actor_id=_actor(request))
    await db.commit()
    return result


# Public onboarding (no auth) - token-bound
@router.get("/public/onboard/{token}")
@limiter.limit("30/minute", key_func=get_ip_key)
async def public_get_employee_onboarding(token: str, request: Request, db: AsyncSession = Depends(get_db)):
    row = await service.resolve_public_invite(db, token)
    from app.core.tenancy.context import tenant_scope

    with tenant_scope(row.institution_id or ""):
        questions = await service.list_questions(db, active_only=True)
    # return only safe fields
    return {
        "employee_id": row.id,
        "employee_code": row.employee_code,
        "display_name": row.display_name,
        "official_email": row.official_email,
        "mobile_masked": service.to_out(row)["mobile_masked"],
        "status": row.status,
        "employee_category": row.employee_category,
        "system_role": row.system_role,
        "onboarding_status": row.onboarding_status,
        "mobile_verified_at": row.mobile_verified_at.isoformat() if row.mobile_verified_at else None,
        "dob": row.dob,
        "gender": row.gender,
        "blood_group": row.blood_group,
        "marital_status": row.marital_status,
        "photo_url": row.photo_url,
        "personal_email": row.personal_email,
        "address_line1": row.address_line1,
        "address_line2": row.address_line2,
        "city": row.city,
        "state_name": row.state_name,
        "postal_code": row.postal_code,
        "country": row.country,
        "qualifications": row.qualifications,
        "experience": row.experience,
        "emergency_contacts": row.emergency_contacts,
        "skills": row.skills,
        "documents": row.documents,
        "notes": row.notes,
        "questions": [
            {
                "key": q.key, "label": q.label, "category": q.category,
                "response_type": q.response_type, "options": q.options, "required": q.required,
            }
            for q in questions
        ],
    }


@router.post("/public/onboard/{token}/otp/send")
@limiter.limit("10/minute", key_func=get_ip_key)
async def public_send_employee_onboarding_otp(token: str, request: Request, db: AsyncSession = Depends(get_db)):
    """Send WhatsApp OTP to the token-bound employee's registered mobile.

    The phone is read from the employee record server-side (never from the
    client), so a code cannot be redirected to another number. Token must
    still resolve to an active, unused, unexpired invitation.
    """
    row = await service.resolve_public_invite(db, token)
    from app.core.tenancy.context import tenant_scope

    try:
        with tenant_scope(row.institution_id or ""):
            result = await GuardianOtpService.send_employee_phone_otp(
                db, phone=row.mobile_number, employee_name=row.display_name, actor_id=None
            )
    except OtpDeliveryError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    except OtpError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    await db.commit()
    return result


@router.post("/public/onboard/{token}/otp/verify")
@limiter.limit("20/minute", key_func=get_ip_key)
async def public_verify_employee_onboarding_otp(token: str, request: Request, payload: dict, db: AsyncSession = Depends(get_db)):
    """Verify the onboarding OTP; stamps mobile_verified_at + otp_verified."""
    row = await service.resolve_public_invite(db, token)
    code = str((payload or {}).get("code") or "")
    from app.core.tenancy.context import tenant_scope

    try:
        with tenant_scope(row.institution_id or ""):
            result = await GuardianOtpService.verify_employee_phone_otp(
                db, phone=row.mobile_number, code=code, actor_id=None
            )
    except OtpError as exc:
        await db.commit()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    from app.core.time import utc_now

    now = utc_now()
    row.mobile_verified_at = now
    row.mobile_verified_by = "employee_self_onboarding"
    if row.onboarding_status in ("not_invited", "invited"):
        row.onboarding_status = "otp_verified"
    await db.commit()
    await db.refresh(row)
    return {**result, "mobile_verified_at": now.isoformat(), "onboarding_status": row.onboarding_status}


@router.post("/public/onboard/{token}/upload")
@limiter.limit("30/minute", key_func=get_ip_key)
async def public_upload_employee_onboarding_file(token: str, request: Request, kind: str = Query(...), file: UploadFile = File(...), db: AsyncSession = Depends(get_db)):
    """Upload photo/document for the token-bound, OTP-verified employee."""
    data = await file.read()
    result = await service.upload_onboarding_file(
        db, token, kind=kind, filename=file.filename or "", content_type=file.content_type or "", data=data
    )
    await db.commit()
    return result


@router.put("/public/onboard/{token}")
@limiter.limit("20/minute", key_func=get_ip_key)
async def public_submit_employee_onboarding(token: str, request: Request, payload: dict, db: AsyncSession = Depends(get_db)):
    row = await service.submit_public_onboarding(db, token, payload or {})
    await db.commit()
    return {"ok": True, "employee_id": row.id, "onboarding_status": row.onboarding_status}
