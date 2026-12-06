import logging

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status

from app.core.authorization import AuthContext, authorize
from app.core.rbac.permissions import Permission
from app.core.tenancy.repository import scope_select
from app.modules.resources.schemas import (
    BoardVisibilityRequest,
    BoardVisibleItem,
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
        stmt = scope_select(select(User.institution_id), User).where(User.id == faculty_id)
        result = await session.execute(stmt)
        inst = result.scalar_one_or_none()
        if inst:
            return inst  # type: ignore[no-any-return]
        stmt = scope_select(select(User.institution_id), User).where(User.firebase_uid == faculty_id)
        result = await session.execute(stmt)
        inst = result.scalar_one_or_none()
        return inst or ""


async def _resolve_institution_for_admin(uid: str) -> str:
    """Resolve institution_id from firebase_uid or email (for admin users)."""
    from sqlalchemy import select

    from app.core.database import get_session_factory
    from app.models.user import User

    factory = get_session_factory()
    async with factory() as session:
        stmt = scope_select(select(User.institution_id), User).where(User.firebase_uid == uid)
        result = await session.execute(stmt)
        inst = result.scalar_one_or_none()
        if inst:
            return inst  # type: ignore[no-any-return]
        stmt = scope_select(select(User.institution_id), User).where(User.id == uid)
        result = await session.execute(stmt)
        inst = result.scalar_one_or_none()
        return inst or ""


@router.post("/upload", response_model=ResourceUploadResponse, status_code=status.HTTP_201_CREATED)
async def upload_resource(
    file: UploadFile = File(...),
    scope: str = Form("faculty_private"),
    allowed_sections: str | None = Form(None),
    subject_code: str | None = Form(None),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.RESOURCE_UPLOAD])),
):
    faculty_id = ctx.uid
    is_admin = Permission.RESOURCE_MANAGE_ANY.value in ctx.permissions
    institution_id = (
        await _resolve_institution_for_admin(faculty_id)
        if is_admin
        else await _resolve_institution(faculty_id)
    )

    if is_admin:
        from sqlalchemy import select

        from app.core.database import get_session_factory
        from app.models.user import User

        factory = get_session_factory()
        async with factory() as session:
            result = await session.execute(scope_select(select(User.id), User).where(User.firebase_uid == faculty_id))
            db_uid = result.scalar_one_or_none()
            if db_uid:
                faculty_id = db_uid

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
        subject_code=subject_code,
        permissions=frozenset(ctx.permissions),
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
    ctx: AuthContext = Depends(authorize(permissions=[Permission.RESOURCE_VIEW])),
):
    is_admin = Permission.RESOURCE_MANAGE_ANY.value in ctx.permissions
    if is_admin:
        institution_id = await _resolve_institution_for_admin(ctx.uid)
        return await ResourceService.admin_list_all(
            institution_id=institution_id,
            permissions=frozenset(ctx.permissions),
        )
    return await ResourceService.list_my_resources(
        ctx.uid, permissions=frozenset(ctx.permissions)
    )


@router.get("/college-resources", response_model=list[ResourceItem])
async def list_college_resources(
    ctx: AuthContext = Depends(authorize(permissions=[Permission.RESOURCE_VIEW])),
):
    institution_id = await _resolve_institution(ctx.uid)
    return await ResourceService.list_college_resources(
        institution_id, ctx.uid, permissions=frozenset(ctx.permissions)
    )


@router.get("/{resource_id}/presigned-url", response_model=PresignedUrlResponse)
async def get_presigned_url(
    resource_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.RESOURCE_VIEW])),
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
    ctx: AuthContext = Depends(authorize()),
):
    result = await ResourceService.delete(
        resource_id,
        ctx.uid,
        permissions=frozenset(ctx.permissions),
        actor_id=ctx.uid,
    )
    if not result.get("success"):
        raise HTTPException(status_code=404, detail=result.get("error"))
    return ResourceActionResponse(success=True)


@router.patch("/{resource_id}/board-visibility", response_model=ResourceActionResponse)
async def set_board_visibility(
    resource_id: str,
    body: BoardVisibilityRequest,
    ctx: AuthContext = Depends(authorize()),
):
    result = await ResourceService.set_board_visibility(
        resource_id=resource_id,
        actor_id=ctx.uid,
        permissions=frozenset(ctx.permissions),
        enabled=body.enabled,
    )
    if not result.get("success"):
        raise HTTPException(status_code=403, detail=result.get("error"))
    return ResourceActionResponse(success=True)


@router.post("/{resource_id}/push-to-session", response_model=PushResponse)
async def push_resource_to_session(
    resource_id: str,
    body: PushToSessionRequest,
    ctx: AuthContext = Depends(authorize()),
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
    ctx: AuthContext = Depends(authorize()),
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


@router.post("/{resource_id}/push-to-smartboard", response_model=PushResponse)
async def push_resource_to_smartboard(
    resource_id: str,
    ctx: AuthContext = Depends(authorize()),
):
    """Push resource to the SmartBoard in the faculty's current timetable room.

    Automatically resolves the target SmartBoard based on:
    1. Active attendance session (from Redis)
    2. Current timetable slot (from DB)
    """
    result = await ResourceService.push_to_current_smartboard(
        resource_id=resource_id,
        faculty_id=ctx.uid,
    )
    if not result.get("success"):
        error = result.get("error", "Push failed")
        if "ACCESS_DENIED" in error:
            code = 403
        elif "NO_ACTIVE_ROOM" in error or "NO_BOARD_IN_ROOM" in error:
            code = 404
        else:
            code = 400
        raise HTTPException(status_code=code, detail=error)
    return PushResponse(
        success=True,
        broadcast_count=result.get("broadcast_count", 0),
    )


# ═══════════════════════════════════════════════════════════════════════════
# ADMIN ENDPOINTS
# ═══════════════════════════════════════════════════════════════════════════


@router.get("/admin/all", response_model=list[ResourceItem])
async def admin_list_all_resources(
    scope: str | None = Query(None),
    is_active: bool | None = Query(None),
    subject_code: str | None = Query(None),
    faculty_id: str | None = Query(None),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.RESOURCE_VIEW])),
):
    institution_id = await _resolve_institution_for_admin(ctx.uid)
    return await ResourceService.admin_list_all(
        institution_id=institution_id,
        scope=scope,
        is_active=is_active,
        subject_code=subject_code,
        faculty_id=faculty_id,
        permissions=frozenset(ctx.permissions),
    )


@router.post("/{resource_id}/restore", response_model=ResourceActionResponse)
async def admin_restore_resource(
    resource_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.RESOURCE_RESTORE])),
):
    result = await ResourceService.admin_restore(
        resource_id=resource_id, actor_id=ctx.uid
    )
    if not result.get("success"):
        raise HTTPException(status_code=404, detail=result.get("error"))
    return ResourceActionResponse(success=True)


@router.delete("/{resource_id}/hard-delete", response_model=ResourceActionResponse)
async def admin_hard_delete_resource(
    resource_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.RESOURCE_HARD_DELETE])),
):
    result = await ResourceService.admin_hard_delete(
        resource_id=resource_id, actor_id=ctx.uid
    )
    if not result.get("success"):
        raise HTTPException(status_code=404, detail=result.get("error"))
    return ResourceActionResponse(success=True)
