import hashlib
import logging
from fastapi import APIRouter, HTTPException, UploadFile, File, Form
from fastapi.responses import FileResponse

from app.schemas.board_update_schema import UpdateManifestResponse, UpdateUploadResponse
from app.services.board.board_update_service import BoardUpdateService

logger = logging.getLogger(__name__)
router = APIRouter()

@router.get("/check-update", response_model=UpdateManifestResponse)
async def check_update():
    """SmartBoard checks for available updates."""
    manifest = await BoardUpdateService.get_latest_manifest()
    if not manifest:
        raise HTTPException(status_code=404, detail="No updates available")
    return manifest

@router.get("/download-update/{filename}")
async def download_update(filename: str):
    """Download update file."""
    file_path = await BoardUpdateService.get_update_file(filename)
    if not file_path:
        raise HTTPException(status_code=404, detail="Update file not found")
    return FileResponse(
        path=file_path,
        media_type="application/octet-stream",
        filename=filename
    )

@router.post("/upload-update", response_model=UpdateUploadResponse)
async def upload_update(
    version: str = Form(...),
    release_notes: str = Form(""),
    force: bool = Form(True),
    file: UploadFile = File(...)
):
    """Admin uploads new update version."""
    content = await file.read()
    sha256 = hashlib.sha256(content).hexdigest()
    
    manifest = await BoardUpdateService.upload_update(
        version=version,
        msi_content=content,
        sha256=sha256,
        release_notes=release_notes,
        force=force
    )
    
    return UpdateUploadResponse(
        success=True,
        version=version,
        message=f"Update v{version} uploaded successfully"
    )

@router.get("/versions")
async def list_versions():
    """List all uploaded update versions."""
    return await BoardUpdateService.list_versions()
