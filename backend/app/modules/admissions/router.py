"""Admissions API - the head of the student spine.

  POST /api/v1/admissions                    record an enquiry (Stage 0)
  GET  /api/v1/admissions                    list, filter by state/campus
  GET  /api/v1/admissions/{id}               read one
  POST /api/v1/admissions/{id}/act           submit | agree_fee | approve | reject | cancel
  POST /api/v1/admissions/{id}/enrol         create the student (Stage 3)
"""

from __future__ import annotations

import logging
import uuid
from pathlib import Path

from fastapi import (
    APIRouter,
    Depends,
    File,
    Header,
    HTTPException,
    Query,
    Request,
    UploadFile,
    status,
)
from fastapi.responses import HTMLResponse, JSONResponse

from app.core.authorization import AuthContext, authorize
from app.core.database import get_session_factory
from app.core.idempotency import (
    IdempotencyConflictError,
    begin_idempotency,
    complete_idempotency,
)
from app.core.limiter import get_ip_key, limiter
from app.core.rbac.permissions import Permission
from app.core.tenancy.context import tenant_scope
from app.core.workflow import (
    CapabilityDeniedError,
    IllegalTransitionError,
    WorkflowNotFoundError,
)
from app.models.institution import Institution
from app.modules.admissions.schemas import (
    AdmissionAct,
    AdmissionCommit,
    AdmissionCreate,
    AdmissionCustomize,
    AdmissionEdit,
    AdmissionEnrol,
    AdmissionGuardianOtpVerifyRequest,
    AttestRequest,
    DocumentVerifyRequest,
    GuardianOtpSendRequest,
    GuardianOtpVerifyRequest,
    PublicAdmissionApply,
)
from app.services.admission_onboarding import (
    OnboardingLinkError,
    apply_public_update,
    resolve_public_admission,
    send_onboarding_link,
)
from app.services.admission_service import (
    AdmissionError,
    AdmissionNotFoundError,
    AdmissionService,
    AdmissionStateError,
)
from app.services.guardian_otp import (
    GuardianOtpService,
    OtpDeliveryError,
    OtpError,
    OtpNotFoundError,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/admissions", tags=["Admissions"])

# Public portal router: mounted WITHOUT the admissions auth/module gates
# (see main.py) — unauthenticated by design, rate-limited per endpoint.
public_router = APIRouter(prefix="/api/v1/admissions/public", tags=["Admissions Public"])

# Upload allowlists. The client-supplied filename/content-type is metadata, not
# an authority: the stored object key is derived from the resolved admission and
# the request's authenticated tenant, and the ContentType comes from the
# allowlist below rather than from the upload header.
_UPLOAD_TYPES: dict[str, dict[str, str]] = {
    "documents": {
        ".pdf": "application/pdf",
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".doc": "application/msword",
        ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    },
    "family-photos": {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".webp": "image/webp",
    },
}


def _validated_extension(filename: str | None, kind: str) -> tuple[str, str]:
    allowed = _UPLOAD_TYPES[kind]
    ext = Path(filename or "").suffix.lower()
    if ext not in allowed:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported file type. Allowed: {', '.join(sorted(allowed))}",
        )
    return ext, allowed[ext]


async def _owned_admission(admission_id: str, ctx: AuthContext) -> dict:
    """Resolve an admission inside the caller's tenant before using it as a key.

    The upload handlers previously interpolated the raw path parameter into an
    R2 object key. AdmissionService.get uses scope_select, so a foreign or
    nonexistent id resolves to None here and the upload is refused before any
    object is written.
    """
    if not ctx.institution_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Tenant context required for admission uploads",
        )
    factory = get_session_factory()
    async with factory() as session:
        admission = await AdmissionService.get(session, admission_id)
    if admission is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Admission not found"
        )
    return admission


@router.post("")
async def create_admission(
    body: AdmissionCreate,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ADMISSION_SUBMIT])),
):
    try:
        return await AdmissionService.create_enquiry(
            body.model_dump(), created_by=ctx.user_id
        )
    except AdmissionError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/commit", status_code=201)
async def commit_admission(
    body: AdmissionCommit,
    idempotency_key: str = Header(..., alias="Idempotency-Key"),
    ctx: AuthContext = Depends(
        authorize(permissions=[Permission.ADMISSION_SUBMIT, Permission.ADMISSION_ENROL])
    ),
):
    """Create an admission and its student record in one atomic step."""
    if not ctx.institution_id:
        raise HTTPException(status_code=403, detail={"error_code": "TENANT_MISMATCH"})
    factory = get_session_factory()
    try:
        async with factory() as session:
            try:
                record, replay = await begin_idempotency(
                    session,
                    institution_id=ctx.institution_id,
                    key=idempotency_key,
                    endpoint="POST /api/v1/admissions/commit",
                    body=body,
                )
                if replay is not None:
                    return JSONResponse(
                        status_code=replay["status_code"], content=replay["body"]
                    )
                result = await AdmissionService.commit_admission(
                    body.model_dump(),
                    actor_id=ctx.user_id,
                    actor_capabilities=ctx.permissions,
                    session=session,
                )
                await complete_idempotency(
                    session, record, status_code=201, response_body=result
                )
                await session.commit()
                return JSONResponse(status_code=201, content=result)
            except Exception:
                await session.rollback()
                raise
    except IdempotencyConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"error_code": exc.code, "message": str(exc)},
        ) from exc
    except (AdmissionNotFoundError, WorkflowNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (AdmissionStateError, IllegalTransitionError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except CapabilityDeniedError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except AdmissionError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/guardian-otp/send")
async def send_guardian_otp(
    body: GuardianOtpSendRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ADMISSION_SUBMIT])),
):
    """Send a WhatsApp OTP to a guardian phone (optional verification)."""
    factory = get_session_factory()
    async with factory() as session:
        try:
            result = await GuardianOtpService.send_guardian_otp(
                session,
                phone=body.phone,
                parent_name=body.parent_name,
                student_name=body.student_name,
                actor_id=ctx.user_id,
            )
        except OtpDeliveryError as exc:
            raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
        except OtpNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except OtpError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        await session.commit()
        return result


@router.post("/guardian-otp/verify")
async def verify_guardian_otp(
    body: GuardianOtpVerifyRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ADMISSION_SUBMIT])),
):
    """Verify a guardian-phone OTP code (attempts persist on failure)."""
    factory = get_session_factory()
    async with factory() as session:
        try:
            result = await GuardianOtpService.verify_guardian_otp(
                session, phone=body.phone, code=body.code, actor_id=ctx.user_id
            )
        except OtpError as exc:
            await session.commit()
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        await session.commit()
        return result


@router.post("/{admission_id}/parent-link")
async def create_parent_link(
    admission_id: str,
    body: dict | None = None,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ADMISSION_SUBMIT])),
):
    """Create a signed link for the guardian to finish an office-created admission.

    Optionally sends the link over WhatsApp to the admission's guardian phone.
    The link updates the same admission; it never creates a second enquiry.
    """
    from app.core.config import settings
    from app.services.admission_parent_link import make_token
    from app.services.whatsapp_service import normalize_number, phone_to_jid, send_text

    factory = get_session_factory()
    async with factory() as session:
        admission = await AdmissionService.get(session, admission_id)
        if admission is None:
            raise HTTPException(status_code=404, detail="Admission not found")
        # The office must verify the guardian's WhatsApp number in the
        # five-step admission wizard before a parent link can be issued.
        if not admission.get("guardian_phone_verified_at"):
            raise HTTPException(
                status_code=409,
                detail="Verify the guardian phone with OTP in the admission wizard first",
            )
        inst = await session.get(Institution, ctx.institution_id)
        slug = getattr(inst, "slug", "") or ""
        token, expires = make_token(
            admission_id=admission_id,
            institution_id=ctx.institution_id,
            slug=slug,
        )
        base = (settings.PUBLIC_BASE_URL or "").rstrip("/")
        url = f"{base}/apply/{slug}?token={token}" if base else token

        sent = False
        if (body or {}).get("send_whatsapp") and admission.get("guardian_phone"):
            jid = phone_to_jid(normalize_number(admission["guardian_phone"]))
            if jid:
                result = await send_text(
                    jid,
                    f"IntelliAttend: complete {admission['application_no']} for "
                    f"{admission['student_name']} using this link: {url}",
                )
                sent = result is not None
        return {
            "url": url,
            "token": token,
            "expires_at": expires,
            "sent_whatsapp": sent,
            "application_no": admission["application_no"],
        }
@router.post("/{admission_id}/guardian-otp/send")
async def send_admission_guardian_otp(
    admission_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ADMISSION_APPROVE])),
):
    """Send an admission-bound WhatsApp OTP to the admission's guardian phone.

    The phone, names and institution are read from the admission record
    server-side; the client cannot redirect the code to another number.
    ``delivery_status="accepted"`` means the gateway accepted the send —
    it is not a delivery confirmation.
    """
    factory = get_session_factory()
    async with factory() as session:
        try:
            result = await GuardianOtpService.send_admission_otp(
                session, admission_id=admission_id, actor_id=ctx.user_id
            )
        except OtpDeliveryError as exc:
            raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
        except OtpNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except OtpError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        await session.commit()
        return result


@router.post("/{admission_id}/guardian-otp/verify")
async def verify_admission_guardian_otp(
    admission_id: str,
    body: AdmissionGuardianOtpVerifyRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ADMISSION_APPROVE])),
):
    """Verify an admission-bound OTP code and stamp the admission.

    Attempts persist on failure (the session commits before the 400).
    A successful verify consumes the code single-use and records the
    verifying administrator on the admission + tenant audit trail.
    """
    factory = get_session_factory()
    async with factory() as session:
        try:
            result = await GuardianOtpService.verify_admission_otp(
                session, admission_id=admission_id, code=body.code, actor_id=ctx.user_id
            )
        except OtpNotFoundError as exc:
            await session.commit()
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except OtpError as exc:
            await session.commit()
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        await session.commit()
        return result


async def _public_institution(slug: str):
    from sqlalchemy import select as _select

    from app.core.tenancy.context import system_context
    from app.models.institution import Institution

    factory = get_session_factory()
    async with factory() as session:
        with system_context("public-admission"):
            inst = (await session.execute(
                _select(Institution).where(Institution.slug == slug)
            )).scalar_one_or_none()
    if inst is None or inst.status in ("archived", "suspended", "exiting"):
        return None
    return inst


@public_router.get("/{slug}")
async def public_portal_info(slug: str):
    """Public portal metadata: identity + all institution-configured choices."""
    from sqlalchemy import select as _select

    from app.core.academic import current_academic_year
    from app.core.settings import get_setting
    from app.core.tenancy.context import tenant_scope
    from app.core.tenancy.repository import scope_select
    from app.models.academic_term import AcademicTerm
    from app.models.campus import Campus
    from app.models.department import Program, Section

    inst = await _public_institution(slug)
    if inst is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Unknown institution")
    factory = get_session_factory()
    async with factory() as session:
        with tenant_scope(inst.id, role="admin", status="active"):
            programmes = (await session.execute(
                scope_select(_select(Program).order_by(Program.name), Program)
            )).scalars().all()
            sections = (await session.execute(
                scope_select(
                    _select(Section).where(Section.deleted_at.is_(None)).order_by(Section.name),
                    Section,
                )
            )).scalars().all()
            campuses = (await session.execute(
                scope_select(_select(Campus).where(Campus.is_active.is_(True)).order_by(Campus.name), Campus)
            )).scalars().all()
            terms = (await session.execute(
                scope_select(_select(AcademicTerm).order_by(AcademicTerm.academic_year), AcademicTerm)
            )).scalars().all()
            current_year = await current_academic_year(session, inst.id)
            admission_types = await get_setting("admission_types", session=session)
            admission_services = await get_setting("admission_services", session=session)
            admission_quotas = await get_setting("admission_quotas", session=session)
            institution_class_levels = await get_setting(
                "class_levels", session=session, exact_scope=True
            )
            class_levels_by_program = {
                p.id: await get_setting(
                    "class_levels", session=session,
                    scope_chain=[("program", p.id)], exact_scope=True,
                )
                for p in programmes
            }
    return {
        "institution_id": inst.id,
        "institution_name": inst.name,
        "slug": inst.slug,
        "academic_year": current_year,
        "admission_types": admission_types,
        "admission_services": admission_services,
        "admission_quotas": admission_quotas,
        "campuses": [{"id": c.id, "name": c.name} for c in campuses],
        "programmes": [{"id": p.id, "name": p.name} for p in programmes],
        "institution_class_levels": institution_class_levels,
        "class_levels_by_program": class_levels_by_program,
        "sections": [
            {"id": s.id, "name": s.name, "programme_id": s.program_id} for s in sections
        ],
        "terms": [
            {
                "id": t.id, "academic_year": t.academic_year,
                "name": t.name, "semester": t.semester, "status": t.status,
            }
            for t in terms
        ],
    }


@public_router.post("/{slug}/apply")
@limiter.limit("10/minute", key_func=get_ip_key)
async def public_apply(slug: str, request: Request, body: PublicAdmissionApply):
    """Unauthenticated online application for one institution (by slug)."""
    from sqlalchemy import select as _select

    from app.core.tenancy.context import tenant_scope
    from app.core.tenancy.repository import scope_select
    from app.models.department import Program, Section

    inst = await _public_institution(slug)
    if inst is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Unknown institution")

    factory = get_session_factory()
    async with factory() as session:
        with tenant_scope(inst.id, role="admin", status="active"):
            data = body.model_dump()
            if data.get("programme_id"):
                found = (await session.execute(scope_select(
                    _select(Program).where(Program.id == data["programme_id"]), Program,
                ))).scalar_one_or_none()
                if found is None:
                    raise HTTPException(status_code=400, detail="Unknown programme")
            if data.get("section_id"):
                found = (await session.execute(scope_select(
                    _select(Section).where(Section.id == data["section_id"]), Section,
                ))).scalar_one_or_none()
                if found is None:
                    raise HTTPException(status_code=400, detail="Unknown section")
            data["source"] = "online_portal"
            try:
                result = await AdmissionService._create_enquiry_in(
                    session, data, created_by="public-portal",
                )
            except AdmissionError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            await session.commit()
    return {
        "admission_id": result["id"],
        "application_no": result["application_no"],
        "state": result["state"],
        "institution_name": inst.name,
    }


def _link_admission(token: str):
    """Validate a signed parent link and return its tenant/admission ids."""
    from app.services.admission_parent_link import LinkError, parse_token

    try:
        return parse_token(token)
    except LinkError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@public_router.get("/link/{token}")
@limiter.limit("30/minute", key_func=get_ip_key)
async def parent_link_info(token: str, request: Request):
    payload = _link_admission(token)
    factory = get_session_factory()
    async with factory() as session:
        with tenant_scope(payload["i"], role="admin", status="active"):
            admission = await AdmissionService.get(session, payload["a"])
    if admission is None:
        raise HTTPException(status_code=404, detail="Admission not found")
    return {
        "application_no": admission["application_no"],
        "institution_id": payload["i"],
        "slug": payload["s"],
        # Full draft is returned so the parent form starts from the office's
        # saved data; identity fields stay locked after the wizard OTP.
        "admission": admission,
        "phone_verified": bool(admission.get("guardian_phone_verified_at")),
    }


@public_router.post("/link/{token}/otp/send")
@limiter.limit("10/minute", key_func=get_ip_key)
async def parent_link_otp_send(token: str, request: Request):
    payload = _link_admission(token)
    factory = get_session_factory()
    async with factory() as session:
        with tenant_scope(payload["i"], role="admin", status="active"):
            admission = await AdmissionService.get(session, payload["a"])
            if admission is None:
                raise HTTPException(status_code=404, detail="Admission not found")
            phone = admission.get("guardian_phone")
            try:
                result = await GuardianOtpService.send_guardian_otp(session, phone=phone)
            except OtpDeliveryError as exc:
                raise HTTPException(status_code=503, detail=str(exc)) from exc
            except OtpError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            await session.commit()
    return result


@public_router.post("/link/{token}/complete")
@limiter.limit("20/minute", key_func=get_ip_key)
async def parent_link_complete(token: str, body: dict, request: Request):
    payload = _link_admission(token)
    data = dict(body)
    otp = str(data.pop("otp", "") or "").strip()
    if not otp:
        raise HTTPException(status_code=400, detail="OTP is required")
    factory = get_session_factory()
    async with factory() as session:
        with tenant_scope(payload["i"], role="admin", status="active"):
            admission = await AdmissionService.get(session, payload["a"])
            if admission is None:
                raise HTTPException(status_code=404, detail="Admission not found")
            phone = admission.get("guardian_phone")
            try:
                await GuardianOtpService.verify_guardian_otp(session, phone=phone, code=otp)
            except OtpError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            # The update path overwrites many fields unconditionally, so start
            # from the office-captured values and let the parent's submission
            # override only what they actually filled.
            merged = dict(admission)
            merged.update(data)
            try:
                result = await AdmissionService._update_enquiry_in(
                    session, payload["a"], merged, actor_id="parent-portal"
                )
            except AdmissionError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            from datetime import UTC, datetime

            from sqlalchemy import select as _select

            from app.core.tenancy.repository import scope_select
            from app.models.admission import Admission

            row = await session.scalar(
                scope_select(
                    _select(Admission).where(Admission.id == payload["a"]), Admission
                )
            )
            if row is not None and row.guardian_phone_verified_at is None:
                row.guardian_phone_verified_at = datetime.now(UTC)
            await session.commit()
    return {
        "application_no": result["application_no"],
        "onboarding_progress": result.get("onboarding_progress"),
        "state": result["state"],
    }


@router.get("")
async def list_admissions(
    state: str | None = Query(None, max_length=200),
    campus_id: str | None = Query(None, max_length=50),
    section_id: str | None = Query(None, max_length=400),
    academic_year: str | None = Query(None, max_length=200),
    admission_type: str | None = Query(None, max_length=400),
    gender: str | None = Query(None, max_length=100),
    class_level: str | None = Query(None, max_length=400),
    deleted: bool = Query(False),
    search: str | None = Query(None, max_length=150),
    sort: str = Query("newest", max_length=30),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ADMISSION_VIEW])),
):
    """Filtered, sorted, paginated admission list — all work happens in SQL."""
    factory = get_session_factory()
    async with factory() as session:
        items, total = await AdmissionService.list_admissions(
            session,
            state=state,
            campus_id=campus_id,
            section_id=section_id,
            academic_year=academic_year,
            admission_type=admission_type,
            gender=gender,
            class_level=class_level,
            deleted=deleted,
            search=search,
            sort=sort,
            limit=limit,
            offset=offset,
        )
        state_counts = await AdmissionService.admission_state_counts(
            session,
            campus_id=campus_id,
            section_id=section_id,
            academic_year=academic_year,
            admission_type=admission_type,
            gender=gender,
            class_level=class_level,
            deleted=deleted,
            search=search,
        )
    return {
        "items": items, "total": total, "limit": limit, "offset": offset,
        "state_counts": state_counts, "sort": sort,
    }


@router.get("/filter-options")
async def admission_filter_options(
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ADMISSION_VIEW])),
):
    """Distinct values for the filter controls, scoped by tenant/campus."""
    factory = get_session_factory()
    async with factory() as session:
        return await AdmissionService.admission_filter_options(session)


@router.put("/{admission_id}")
async def update_admission(
    admission_id: str,
    body: AdmissionCreate,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ADMISSION_SUBMIT])),
):
    try:
        return await AdmissionService.update_enquiry(
            admission_id, body.model_dump(), actor_id=ctx.user_id
        )
    except AdmissionNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except AdmissionStateError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except AdmissionError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/{admission_id}/act")
async def act_on_admission(
    admission_id: str,
    body: AdmissionAct,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ADMISSION_SUBMIT])),
):
    try:
        return await AdmissionService.act(
            admission_id,
            body.action,
            actor_id=ctx.user_id,
            actor_capabilities=ctx.permissions,
            comment=body.comment,
            fee_structure_id=body.fee_structure_id,
        )
    except (AdmissionNotFoundError, WorkflowNotFoundError) as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except (AdmissionStateError, IllegalTransitionError) as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except CapabilityDeniedError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except AdmissionError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/{admission_id}/enrol")
async def enrol_admission(
    admission_id: str,
    body: AdmissionEnrol,
    idempotency_key: str = Header(..., alias="Idempotency-Key"),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ADMISSION_ENROL])),
):
    if not ctx.institution_id:
        raise HTTPException(status_code=403, detail={"error_code": "TENANT_MISMATCH"})
    factory = get_session_factory()
    try:
        async with factory() as session:
            try:
                record, replay = await begin_idempotency(
                    session,
                    institution_id=ctx.institution_id,
                    key=idempotency_key,
                    endpoint="POST /api/v1/admissions/{id}/enrol",
                    body=body,
                )
                if replay is not None:
                    return JSONResponse(
                        status_code=replay["status_code"], content=replay["body"]
                    )
                result = await AdmissionService.enrol(
                    admission_id,
                    session=session,
                    roll_number=body.roll_number,
                    academic_year=body.academic_year,
                    semester=body.semester,
                    actor_id=ctx.user_id,
                    actor_capabilities=ctx.permissions,
                )
                await complete_idempotency(
                    session, record, status_code=200, response_body=result
                )
                await session.commit()
                return result
            except Exception:
                await session.rollback()
                raise
    except IdempotencyConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"error_code": exc.code, "message": str(exc)},
        ) from exc
    except AdmissionNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except AdmissionStateError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except AdmissionError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.get("/seat-matrix")
async def seat_matrix(
    academic_year: str | None = Query(None, max_length=7),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ADMISSION_VIEW])),
):
    factory = get_session_factory()
    async with factory() as session:
        return {"items": await AdmissionService.seat_matrix(session, academic_year=academic_year)}


@router.get("/merit-list")
async def merit_list(
    programme_id: str | None = Query(None, max_length=20),
    academic_year: str | None = Query(None, max_length=7),
    state: str | None = Query(None, max_length=40),
    limit: int = Query(100, ge=1, le=500),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ADMISSION_VIEW])),
):
    factory = get_session_factory()
    async with factory() as session:
        return {"items": await AdmissionService.merit_list(
            session, programme_id=programme_id, academic_year=academic_year,
            state=state, limit=limit,
        )}


@router.put("/{admission_id}/edit")
async def edit_admission_full(
    admission_id: str,
    body: AdmissionEdit,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ADMISSION_SUBMIT])),
):
    """Full editor for an existing admission: every field and record tab is
    editable regardless of workflow state (for administrative corrections)."""
    try:
        return await AdmissionService.edit_existing(
            admission_id,
            body.model_dump(),
            actor_id=ctx.user_id,
        )
    except AdmissionNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except AdmissionStateError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except AdmissionError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.put("/{admission_id}/customize")
async def customize_admission(
    admission_id: str,
    body: AdmissionCustomize,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ADMISSION_SUBMIT])),
):
    """Change admission number, placement (course/year/class/programme/section)
    and service context/facilities for any existing admission, including
    already-enrolled students."""
    try:
        return await AdmissionService.customize(
            admission_id,
            body.model_dump(exclude_unset=True),
            actor_id=ctx.user_id,
        )
    except AdmissionNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except AdmissionStateError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except AdmissionError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.get("/{admission_id}")
async def get_admission(
    admission_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ADMISSION_VIEW])),
):
    factory = get_session_factory()
    async with factory() as session:
        out = await AdmissionService.get(session, admission_id)
    if out is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Admission not found"
        )
    return out


@router.get("/{admission_id}/checklist")
async def admission_checklist(
    admission_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ADMISSION_VIEW])),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await AdmissionService.checklist(session, admission_id)
        except AdmissionNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.get("/{admission_id}/enrolment-readiness")
async def admission_enrolment_readiness(
    admission_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ADMISSION_VIEW])),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await AdmissionService.enrolment_readiness(session, admission_id)
        except AdmissionNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.post("/{admission_id}/documents/{document_id}/verify")
async def verify_admission_document(
    admission_id: str,
    document_id: str,
    body: DocumentVerifyRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ADMISSION_SUBMIT])),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            out = await AdmissionService.verify_document(
                session, admission_id, document_id,
                verified=body.verified, actor_id=ctx.user_id,
            )
            await session.commit()
            return out
        except AdmissionNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.get("/{admission_id}/print")
async def print_admission(
    admission_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ADMISSION_VIEW])),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            html = await AdmissionService.print_html(session, admission_id)
        except AdmissionNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return HTMLResponse(content=html)


@router.delete("/{admission_id}")
async def delete_admission(
    admission_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ADMISSION_DELETE])),
):
    """Permanently soft-delete an admission (admin only, display-only tombstone)."""
    try:
        return await AdmissionService.delete_admission(admission_id, actor_id=ctx.user_id)
    except AdmissionNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except AdmissionStateError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except AdmissionError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/{admission_id}/attest")
async def attest_admission_tab(
    admission_id: str,
    body: AttestRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ADMISSION_SUBMIT])),
):
    """Stamp a tab as attested-none for onboarding progress."""
    factory = get_session_factory()
    async with factory() as session:
        try:
            result = await AdmissionService.attest(
                session, admission_id, body.tab, actor_id=ctx.user_id
            )
        except AdmissionNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except AdmissionStateError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        except AdmissionError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        await session.commit()
        return result


@router.get("/{admission_id}/subjects")
async def get_admission_subjects(
    admission_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ADMISSION_VIEW])),
):
    factory = get_session_factory()
    async with factory() as session:
        from sqlalchemy import select

        from app.core.tenancy.repository import scope_select
        from app.models.department import Course, Program, Section
        from app.services.admission_service import AdmissionService
        try:
            adm = await AdmissionService.get(session, admission_id)
        except Exception:
            adm = None
        if adm is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Admission not found")
        items: list[dict] = []
        section_id = adm.get("section_id")
        program_id = adm.get("programme_id") or adm.get("program_id")
        department_id = None

        if section_id:
            sec = (await session.execute(scope_select(select(Section).where(Section.id == section_id), Section))).scalar_one_or_none()
            if sec is not None:
                program_id = program_id or sec.program_id
        if program_id:
            prog = (await session.execute(scope_select(select(Program).where(Program.id == program_id), Program))).scalar_one_or_none()
            if prog is not None:
                department_id = prog.department_id

        if department_id:
            courses = (await session.execute(
                scope_select(select(Course).where(Course.department_id == department_id), Course).order_by(Course.code)
            )).scalars().all()
            for c in courses:
                items.append({"code": c.code, "name": c.name, "type": "Compulsory", "credits": c.credits})
        return {"items": items}

@router.post("/{admission_id}/documents/upload")
async def upload_admission_document(
    admission_id: str,
    file: UploadFile = File(...),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ADMISSION_SUBMIT])),
):
    admission = await _owned_admission(admission_id, ctx)
    data = await file.read()
    if len(data) > 10 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="File too large (max 10MB)")
    ext, content_type = _validated_extension(file.filename, "documents")
    from app.core.config import settings
    from app.services.storage.r2_client import compute_sha256, get_r2_client
    client = get_r2_client()
    if not client:
        raise HTTPException(status_code=503, detail="Storage not configured")
    key = f"admissions/{ctx.institution_id}/{admission['id']}/documents/{uuid.uuid4().hex}{ext}"
    sha = compute_sha256(data)
    try:
        client.put_object(Bucket=settings.R2_BUCKET_NAME, Key=key, Body=data, ContentType=content_type)
    except Exception as exc:
        logger.exception("R2 upload failed")
        raise HTTPException(status_code=502, detail="Upload failed") from exc
    return {"attachment_key": key, "attachment_name": file.filename, "size_bytes": len(data), "sha256": sha, "content_type": content_type}


@router.post("/{admission_id}/family-photos/upload")
async def upload_admission_family_photo(
    admission_id: str,
    file: UploadFile = File(...),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ADMISSION_SUBMIT])),
):
    admission = await _owned_admission(admission_id, ctx)
    data = await file.read()
    if len(data) > 5 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="File too large (max 5MB)")
    ext, content_type = _validated_extension(file.filename, "family-photos")
    from app.core.config import settings
    from app.services.storage.r2_client import compute_sha256, get_r2_client
    client = get_r2_client()
    if not client:
        raise HTTPException(status_code=503, detail="Storage not configured")
    key = f"admissions/{ctx.institution_id}/{admission['id']}/family-photos/{uuid.uuid4().hex}{ext}"
    sha = compute_sha256(data)
    try:
        client.put_object(Bucket=settings.R2_BUCKET_NAME, Key=key, Body=data, ContentType=content_type)
    except Exception as exc:
        logger.exception("R2 upload failed")
        raise HTTPException(status_code=502, detail="Upload failed") from exc
    return {"attachment_key": key, "attachment_name": file.filename, "size_bytes": len(data), "sha256": sha, "content_type": content_type}



@router.post("/{admission_id}/onboarding-link/send")
async def send_admission_onboarding_link(
    admission_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ADMISSION_SUBMIT])),
):
    """Send a secure guardian onboarding link (WhatsApp) for post-enrolment completion.

    The link is bound to the admission + verified guardian phone and expires.
    It allows the guardian to complete parent-fillable sections only.
    """
    factory = get_session_factory()
    async with factory() as session:
        try:
            result = await send_onboarding_link(session, admission_id=admission_id, actor_id=ctx.user_id)
        except OnboardingLinkError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        await session.commit()
        return result


@public_router.get("/onboard/{token}")
@limiter.limit("30/minute", key_func=get_ip_key)
async def public_onboarding_get(token: str, request: Request):
    try:
        return await resolve_public_admission(token)
    except OnboardingLinkError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc


@public_router.put("/onboard/{token}")
@limiter.limit("20/minute", key_func=get_ip_key)
async def public_onboarding_update(token: str, request: Request):
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid payload")
    try:
        return await apply_public_update(token, body)
    except OnboardingLinkError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
