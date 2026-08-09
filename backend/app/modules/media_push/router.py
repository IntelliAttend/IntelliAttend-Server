import logging

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status

from app.core.rbac.clearance import ClearanceContext, verify_clearance_axis
from app.modules.media_push.schemas import (
    MediaPushActiveResponse,
    MediaPushClearRequest,
    MediaPushRequest,
    MediaPushResponse,
    MediaPushScheduleResponse,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/v2/admin/media-push", tags=["Admin: Media Push"])

ALLOWED_MEDIA_TYPES = {
    "video/mp4",
    "video/webm",
    "video/quicktime",
    "video/x-msvideo",
    "image/jpeg",
    "image/png",
    "image/gif",
    "image/webp",
}

ALLOWED_EXTENSIONS = {
    ".mp4",
    ".webm",
    ".mov",
    ".avi",
    ".jpg",
    ".jpeg",
    ".png",
    ".gif",
    ".webp",
}


@router.post("/upload")
async def upload_media(
    file: UploadFile = File(...),
    ctx: ClearanceContext = Depends(
        verify_clearance_axis(
            required_axis=["infra", "academic"],
            required_scopes=["smartboards:write"],
            min_clearance=2,
        )
    ),
):
    """Upload a media file to R2 and return the presigned URL."""
    if not file.filename:
        raise HTTPException(status_code=400, detail="No filename provided")

    ext = "." + file.filename.rsplit(".", 1)[-1].lower() if "." in file.filename else ""
    if ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"File type {ext} not allowed. Accepted: {', '.join(sorted(ALLOWED_EXTENSIONS))}",
        )

    content_type = file.content_type or ""
    if content_type and content_type not in ALLOWED_MEDIA_TYPES:
        raise HTTPException(
            status_code=400,
            detail=f"Content type {content_type} not allowed",
        )

    file_data = await file.read()
    if not file_data:
        raise HTTPException(status_code=400, detail="Empty file")

    from app.services.storage.r2_client import generate_presigned_url, upload_to_r2

    storage_path = await upload_to_r2(
        data=file_data,
        institution_id="media_push",
        scope="media",
        file_name=file.filename,
    )

    if not storage_path:
        raise HTTPException(status_code=500, detail="Failed to upload to storage")

    presigned_url = await generate_presigned_url(storage_path, expires_in=86400 * 7)
    if not presigned_url:
        raise HTTPException(status_code=500, detail="Failed to generate download URL")

    media_type = "video" if ext in {".mp4", ".webm", ".mov", ".avi"} else "image"

    return {
        "url": presigned_url,
        "storage_path": storage_path,
        "media_type": media_type,
        "filename": file.filename,
        "size_bytes": len(file_data),
    }


@router.post("/push")
async def push_media(
    body: MediaPushRequest,
    ctx: ClearanceContext = Depends(
        verify_clearance_axis(
            required_axis=["infra", "academic"],
            required_scopes=["smartboards:write"],
            min_clearance=2,
        )
    ),
):
    """Push media to targeted SmartBoards (immediate or scheduled)."""
    from app.modules.media_push.service import MediaPushService

    result = await MediaPushService.push_media(body, admin_uid=ctx.uid)
    return result


@router.post("/schedule")
async def schedule_media(
    body: MediaPushRequest,
    ctx: ClearanceContext = Depends(
        verify_clearance_axis(
            required_axis=["infra", "academic"],
            required_scopes=["smartboards:write"],
            min_clearance=2,
        )
    ),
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
    ctx: ClearanceContext = Depends(
        verify_clearance_axis(
            required_axis=["infra", "academic"],
            required_scopes=["smartboards:read"],
            min_clearance=1,
        )
    ),
):
    """List all active media push sessions."""
    from app.modules.media_push.service import MediaPushService

    pushes = await MediaPushService.get_active_pushes()
    return {"pushes": pushes}


@router.post("/{session_id}/clear")
async def clear_media(
    session_id: str,
    ctx: ClearanceContext = Depends(
        verify_clearance_axis(
            required_axis=["infra", "academic"],
            required_scopes=["smartboards:write"],
            min_clearance=2,
        )
    ),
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
    ctx: ClearanceContext = Depends(
        verify_clearance_axis(
            required_axis=["infra", "academic"],
            required_scopes=["smartboards:write"],
            min_clearance=2,
        )
    ),
):
    """Delete a media push session. Clears if active."""
    from app.modules.media_push.service import MediaPushService

    deleted = await MediaPushService.delete_session(session_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Session not found")
    return {"status": "deleted", "id": session_id}


@router.get("/schedules")
async def list_schedules(
    ctx: ClearanceContext = Depends(
        verify_clearance_axis(
            required_axis=["infra", "academic"],
            required_scopes=["smartboards:read"],
            min_clearance=1,
        )
    ),
):
    """List all scheduled media push sessions."""
    from app.modules.media_push.service import MediaPushService

    schedules = await MediaPushService.get_schedules()
    return {"schedules": schedules}


@router.patch("/schedules/{session_id}")
async def update_schedule(
    session_id: str,
    body: dict,
    ctx: ClearanceContext = Depends(
        verify_clearance_axis(
            required_axis=["infra", "academic"],
            required_scopes=["smartboards:write"],
            min_clearance=2,
        )
    ),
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
    ctx: ClearanceContext = Depends(
        verify_clearance_axis(
            required_axis=["infra", "academic"],
            required_scopes=["smartboards:write"],
            min_clearance=2,
        )
    ),
):
    """Delete a scheduled media push."""
    from app.modules.media_push.service import MediaPushService

    deleted = await MediaPushService.delete_session(session_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Session not found")
    return {"status": "deleted", "id": session_id}
