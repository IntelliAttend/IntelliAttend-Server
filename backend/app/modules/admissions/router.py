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

from fastapi import APIRouter, Depends, File, Header, HTTPException, Query, UploadFile, status
from fastapi.responses import JSONResponse

from app.core.authorization import AuthContext, authorize
from app.core.database import get_session_factory
from app.core.idempotency import (
    IdempotencyConflictError,
    begin_idempotency,
    complete_idempotency,
)
from app.core.rbac.permissions import Permission
from app.core.workflow import (
    CapabilityDeniedError,
    IllegalTransitionError,
    WorkflowNotFoundError,
)
from app.modules.admissions.schemas import (
    AdmissionAct,
    AdmissionCreate,
    AdmissionEnrol,
)
from app.services.admission_service import (
    AdmissionError,
    AdmissionNotFoundError,
    AdmissionService,
    AdmissionStateError,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/admissions", tags=["Admissions"])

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


@router.get("")
async def list_admissions(
    state: str | None = Query(None, max_length=40),
    campus_id: str | None = Query(None, max_length=20),
    section_id: str | None = Query(None, max_length=50),
    search: str | None = Query(None, max_length=150),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ADMISSION_VIEW])),
):
    factory = get_session_factory()
    async with factory() as session:
        items, total = await AdmissionService.list_admissions(
            session,
            state=state,
            campus_id=campus_id,
            section_id=section_id,
            search=search,
            limit=limit,
            offset=offset,
        )
    return {"items": items, "total": total, "limit": limit, "offset": offset}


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

