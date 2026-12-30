from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile, status

from app.core.authorization import AuthContext, authorize
from app.core.database import get_session_factory
from app.core.rbac.permissions import Permission
from app.core.tenancy.quotas import gated_quota
from app.core.tenancy.scoped import assert_section_in_scope, request_scope
from app.modules.students import schemas
from app.modules.students.service import StudentService

router = APIRouter(prefix="/v2/admin/students", tags=["Admin: Students"])

# Additive photo upload for the flower_new_one card theme. The client crops to
# 3:4 before posting; the server only enforces type and a 2 MB limit.
PHOTO_TYPES = frozenset({"image/jpeg", "image/png", "image/webp"})
MAX_PHOTO_BYTES = 2 * 1024 * 1024


@router.post("/photo/upload")
async def upload_student_photo(
    file: UploadFile = File(...),
    ctx: AuthContext = Depends(authorize()),
):
    content_type = (file.content_type or "").lower()
    if content_type not in PHOTO_TYPES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Photo must be a JPG, PNG or WEBP image.",
        )
    data = await file.read()
    if not data:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Empty file")
    if len(data) > MAX_PHOTO_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="Photo must be 2 MB or smaller.",
        )

    from app.services.storage.r2_client import generate_presigned_url, upload_to_r2

    storage_path = await upload_to_r2(
        data=data,
        institution_id=str(ctx.institution_id or "students"),
        scope="student-photos",
        file_name=file.filename or "photo.webp",
    )
    if not storage_path:
        raise HTTPException(status_code=500, detail="Failed to upload photo")

    url = await generate_presigned_url(storage_path, expires_in=86400 * 365)
    if not url:
        raise HTTPException(status_code=500, detail="Failed to generate photo URL")
    return {"url": url, "storage_path": storage_path}


@router.get("", response_model=list[schemas.StudentResponse])
async def list_students(
    request: Request,
    limit: int = Query(100, ge=1, le=5000),
    offset: int = Query(0, ge=0),
    department: str | None = Query(None),
    section: str | None = Query(None),
    ctx: AuthContext = Depends(authorize()),
):
    factory = get_session_factory()
    async with factory() as session:
        resource_ids = await request_scope(session, request, ctx)
    return await StudentService.list_students(
        limit=limit,
        offset=offset,
        department=department,
        section=section,
        resource_ids=resource_ids,
    )


@router.get("/{student_id}")
async def get_student(
    student_id: str,
    ctx: AuthContext = Depends(authorize()),
):
    result = await StudentService.get_student(student_id)
    if not result:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Student not found")
    return result


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_student(
    request: Request,
    body: schemas.CreateStudentRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.STUDENT_CREATE])),
    _quota: AuthContext = Depends(gated_quota("student_records")),
):
    from app.core.tenancy.context import get_required_tenant

    payload = body.model_dump(exclude_none=True)
    factory = get_session_factory()
    async with factory() as session:
        await assert_section_in_scope(session, request, ctx, payload.get("section_id"))
    tctx = get_required_tenant()
    try:
        result = await StudentService.create_student(
            payload, actor_id=ctx.user_id,
            institution_id=tctx.tenant_id if tctx else "",
        )
        return {"success": True, "student": result}
    except ValueError as e:
        if str(e) == "STUDENT_EXISTS":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="A student with this roll number or email already exists",
            )
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.put("/{student_id}")
async def update_student(
    student_id: str,
    body: schemas.UpdateStudentRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.STUDENT_UPDATE])),
):
    try:
        await StudentService.update_student(student_id, body.model_dump(exclude_none=True))
        return {"success": True, "message": "Student updated."}
    except ValueError as e:
        if str(e) == "VERSION_CONFLICT":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Student was changed by someone else. Reload and retry.",
            )
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except Exception:
        raise HTTPException(status_code=500, detail="Failed to update student.")


@router.delete("/{student_id}")
async def delete_student(
    student_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.STUDENT_UPDATE])),
):
    try:
        await StudentService.delete_student(student_id)
        return {"success": True, "message": "Student archived."}
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))


@router.post("/{student_id}/reset-device", response_model=schemas.ResetDeviceResponse)
async def reset_student_device(
    student_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.STUDENT_UPDATE])),
):
    try:
        await StudentService.reset_device(student_id, ctx.uid)
        return schemas.ResetDeviceResponse(student_id=student_id)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))


@router.post("/allot-section", status_code=status.HTTP_200_OK)
async def allot_section(
    body: schemas.AllotSectionRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ADMISSION_SUBMIT])),
):
    try:
        count = await StudentService.allot_section(body.student_ids, body.section_id)
        return {"success": True, "allotted": count}
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.post("/swap-sections", status_code=status.HTTP_200_OK)
async def swap_sections(
    body: schemas.SwapSectionsRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.ADMISSION_SUBMIT])),
):
    try:
        await StudentService.swap_sections(body.student_id, body.other_student_id)
        return {"success": True, "swapped": 2}
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.post("/allot-roll-numbers", status_code=status.HTTP_200_OK)
async def allot_roll_numbers(
    body: schemas.AllotRollNumbersRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.STUDENT_UPDATE])),
):
    try:
        count = await StudentService.allot_roll_numbers(body.assignments)
        return {"success": True, "allotted": count}
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.post("/{user_id}/toggle-status", response_model=schemas.ToggleStatusResponse)
async def toggle_student_status(
    user_id: str,
    body: schemas.ToggleStatusRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.STUDENT_UPDATE])),
):
    try:
        new_status = await StudentService.toggle_status(user_id, body.current_status, ctx.uid)
        return schemas.ToggleStatusResponse(user_id=user_id, new_status=new_status)
    except ValueError as e:
        if str(e) in ("STALE_STATUS", "NOT_A_STUDENT"):
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(e))
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
