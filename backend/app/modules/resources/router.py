import logging

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status

from app.core.rbac.clearance import ClearanceContext, verify_clearance_axis
from app.modules.resources.schemas import (
    PresignedUrlResponse,
    PushResponse,
    PushToSectionRequest,
    PushToSessionRequest,
    ResourceActionResponse,
    ResourceItem,
    ResourceUploadResponse,
)
from app.modules.resources.service import ResourceService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/resources", tags=["Faculty: Resources"])


async def _resolve_institution(faculty_id: str) -> str:
    from sqlalchemy import select
    from app.core.database import get_session_factory
    from app.models.user import User
    factory = get_session_factory()
    async with factory() as session:
        stmt = select(User.institution_id).where(User.id == faculty_id)
        result = await session.execute(stmt)
        inst = result.scalar_one_or_none()
        return inst or ""


@router.post("/upload", response_model=ResourceUploadResponse, status_code=status.HTTP_201_CREATED)
async def upload_resource(
    file: UploadFile = File(...),
    scope: str = "faculty_private",
    allowed_sections: str | None = None,
    ctx: ClearanceContext = Depends(verify_clearance_axis(
        required_axis=["academic"],
        required_scopes=["resources:write"],
        min_clearance=1,
    )),
):
    faculty_id = ctx.uid
    institution_id = await _resolve_institution(faculty_id)

    file_data = await file.read()
    if not file_data:
        raise HTTPException(status_code=400, detail="Empty file")

    sections = None
    if allowed_sections:
        sections = [s.strip() for s in allowed_sections.split(",") if s.strip()]

    result = await ResourceService.upload(
        institution_id=institution_id,
        faculty_id=faculty_id,
        file_data=file_data,
        file_name=file.filename or "unnamed",
        mime_type=file.content_type or "application/octet-stream",
        scope=scope,
        allowed_sections=sections,
    )

    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "Upload failed"))

    return ResourceUploadResponse(
        success=True,
        resource_id=result.get("resource_id"),
        dedup=result.get("dedup", False),
    )


@router.get("/my-resources", response_model=list[ResourceItem])
async def list_my_resources(
    ctx: ClearanceContext = Depends(verify_clearance_axis(
        required_axis=["academic"],
        required_scopes=["resources:read"],
        min_clearance=1,
    )),
):
    return await ResourceService.list_my_resources(ctx.uid)


@router.get("/college-resources", response_model=list[ResourceItem])
async def list_college_resources(
    ctx: ClearanceContext = Depends(verify_clearance_axis(
        required_axis=["academic", "infra"],
        required_scopes=["resources:read"],
        min_clearance=1,
    )),
):
    institution_id = await _resolve_institution(ctx.uid)
    return await ResourceService.list_college_resources(institution_id)


@router.get("/{resource_id}/presigned-url", response_model=PresignedUrlResponse)
async def get_presigned_url(
    resource_id: str,
    ctx: ClearanceContext = Depends(verify_clearance_axis(
        required_axis=["academic"],
        required_scopes=["resources:read"],
        min_clearance=1,
    )),
):
    result = await ResourceService.get_presigned_url(resource_id, ctx.uid)
    if not result.get("success"):
        code = 403 if result.get("error") == "ACCESS_DENIED" else 404
        raise HTTPException(status_code=code, detail=result.get("error"))
    return PresignedUrlResponse(
        success=True,
        url=result.get("url"),
        resource_id=result.get("resource_id"),
        file_name=result.get("file_name"),
        mime_type=result.get("mime_type"),
        expires_in=result.get("expires_in"),
    )


@router.delete("/{resource_id}", response_model=ResourceActionResponse)
async def delete_resource(
    resource_id: str,
    ctx: ClearanceContext = Depends(verify_clearance_axis(
        required_axis=["academic"],
        required_scopes=["resources:write"],
        min_clearance=1,
    )),
):
    result = await ResourceService.delete(resource_id, ctx.uid)
    if not result.get("success"):
        raise HTTPException(status_code=404, detail=result.get("error"))
    return ResourceActionResponse(success=True)


@router.post("/{resource_id}/push-to-session", response_model=PushResponse)
async def push_resource_to_session(
    resource_id: str,
    body: PushToSessionRequest,
    ctx: ClearanceContext = Depends(verify_clearance_axis(
        required_axis=["academic"],
        required_scopes=["resources:write"],
        min_clearance=1,
    )),
):
    result = await ResourceService.push_to_session(
        resource_id=resource_id,
        session_id=body.session_id,
        faculty_id=ctx.uid,
    )
    if not result.get("success"):
        code = 403 if result.get("error") == "ACCESS_DENIED" else 404
        raise HTTPException(status_code=code, detail=result.get("error"))
    return PushResponse(
        success=True,
        broadcast_count=result.get("broadcast_count", 0),
    )


@router.post("/{resource_id}/push-to-section", response_model=PushResponse)
async def push_resource_to_section(
    resource_id: str,
    body: PushToSectionRequest,
    ctx: ClearanceContext = Depends(verify_clearance_axis(
        required_axis=["academic"],
        required_scopes=["resources:write"],
        min_clearance=1,
    )),
):
    result = await ResourceService.push_to_section(
        resource_id=resource_id,
        section_id=body.section_id,
        faculty_id=ctx.uid,
    )
    if not result.get("success"):
        code = 403 if result.get("error") == "ACCESS_DENIED" else 404
        raise HTTPException(status_code=code, detail=result.get("error"))
    return PushResponse(
        success=True,
        broadcast_count=result.get("broadcast_count", 0),
    )
