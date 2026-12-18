import logging

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status

from app.core.authorization import AuthContext, authorize
from app.core.rbac.permissions import Permission
from app.modules.media_push.schemas import (
    MediaPushActiveResponse,
    MediaPushClearRequest,
    MediaPushRequest,
    MediaPushResponse,
    MediaPushScheduleResponse,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/v2/admin/media-push", tags=["Admin: Media Push"])

# Type, size and TTL rules for board media live in the single kind policy:
# app/core/tenancy/artifact_policy.py (kind="media_push"). Duplicating them
# here is how the old pipeline drifted into three different limits.


@router.post("/upload")
async def upload_media(
    file: UploadFile = File(...),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.NOTIFICATION_SEND])),
):
    """Upload board media through the artifact engine and return its URL."""
    if not file.filename:
        raise HTTPException(status_code=400, detail="No filename provided")

    file_data = await file.read()
    ext = "." + file.filename.rsplit(".", 1)[-1].lower() if "." in file.filename else ""

    from app.core.database import get_session_factory
    from app.services.storage.artifact_service import ArtifactService, ArtifactServiceError

    factory = get_session_factory()
    async with factory() as session:
        try:
            artifact = await ArtifactService.upload(
                session,
                data=file_data,
                file_name=file.filename,
                mime_type=file.content_type or "",
                kind="media_push",
                entity_type="media_push",
                owner_id=ctx.user_id,
                actor_id=ctx.user_id,
            )
            issued = await ArtifactService.get_url(
                session, artifact_id=artifact.id, actor_id=ctx.user_id, role=ctx.role
            )
            await session.commit()
        except ArtifactServiceError as exc:
            raise HTTPException(
                status_code=exc.status_code,
                detail={"error_code": exc.code, "message": exc.message},
            ) from exc

    media_type = "video" if ext in {".mp4", ".webm", ".mov", ".avi"} else "image"
    return {
        "url": issued["url"],
        "storage_path": artifact.storage_path,
        "media_type": media_type,
        "filename": file.filename,
        "size_bytes": len(file_data),
    }


@router.post("/push")
async def push_media(
    body: MediaPushRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.NOTIFICATION_SEND])),
):
    """Push media to targeted SmartBoards (immediate or scheduled)."""
    from app.modules.media_push.service import MediaPushService

    result = await MediaPushService.push_media(body, admin_uid=ctx.uid)
    return result


@router.post("/schedule")
async def schedule_media(
    body: MediaPushRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.NOTIFICATION_SEND])),
):
    """Create a recurring media push schedule."""
    from app.modules.media_push.service import MediaPushService

    if not body.schedule:
        raise HTTPException(
            status_code=400,
            detail="Schedule config required. Use /push for immediate pushes.",
        )

    result = await MediaPushService.push_media(body, admin_uid=ctx.uid)
    return result


@router.get("/active")
async def list_active_pushes(
    ctx: AuthContext = Depends(authorize(permissions=[Permission.NOTIFICATION_VIEW])),
):
    """List all active media push sessions."""
    from app.modules.media_push.service import MediaPushService

    pushes = await MediaPushService.get_active_pushes()
    return {"pushes": pushes}


@router.post("/{session_id}/clear")
async def clear_media(
    session_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.NOTIFICATION_SEND])),
):
    """Clear media from all boards that received it."""
    from app.modules.media_push.service import MediaPushService

    result = await MediaPushService.clear_media(session_id)
    if "error" in result:
        raise HTTPException(status_code=404, detail=result["error"])
    return result


@router.delete("/{session_id}")
async def delete_media_push(
    session_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.NOTIFICATION_SEND])),
):
    """Delete a media push session. Clears if active."""
    from app.modules.media_push.service import MediaPushService

    deleted = await MediaPushService.delete_session(session_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Session not found")
    return {"status": "deleted", "id": session_id}


@router.get("/schedules")
async def list_schedules(
    ctx: AuthContext = Depends(authorize(permissions=[Permission.NOTIFICATION_VIEW])),
):
    """List all scheduled media push sessions."""
    from app.modules.media_push.service import MediaPushService

    schedules = await MediaPushService.get_schedules()
    return {"schedules": schedules}


@router.patch("/schedules/{session_id}")
async def update_schedule(
    session_id: str,
    body: dict,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.NOTIFICATION_SEND])),
):
    """Update a schedule's config."""
    from app.modules.media_push.schemas import ScheduleConfig
    from app.modules.media_push.service import MediaPushService

    schedule = ScheduleConfig(**body)
    result = await MediaPushService.update_schedule(session_id, schedule)
    if not result:
        raise HTTPException(status_code=404, detail="Session not found")
    return result


@router.delete("/schedules/{session_id}")
async def delete_schedule(
    session_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.NOTIFICATION_SEND])),
):
    """Delete a scheduled media push."""
    from app.modules.media_push.service import MediaPushService

    deleted = await MediaPushService.delete_session(session_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Session not found")
    return {"status": "deleted", "id": session_id}
