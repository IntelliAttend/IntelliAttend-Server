import hashlib
import logging
import os

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse

from app.core.authorization import AuthContext, authorize
from app.core.rbac.permissions import Permission
from app.schemas.board_update_schema import UpdateManifestResponse, UpdateUploadResponse
from app.services.board.board_update_service import BoardUpdateService

logger = logging.getLogger(__name__)
router = APIRouter()


async def _read_firmware_capped(file: UploadFile) -> bytes:
    """Read an upload with a hard size cap (QE-012) — abort past the cap
    instead of buffering an unbounded body into memory."""
    from app.services.board.board_update_service import MAX_FIRMWARE_BYTES

    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await file.read(1024 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > MAX_FIRMWARE_BYTES:
            raise HTTPException(status_code=413, detail="FIRMWARE_TOO_LARGE")
        chunks.append(chunk)
    return b"".join(chunks)


def _firmware_http_error(exc: ValueError) -> HTTPException:
    code = str(exc)
    status_code = 413 if code == "FIRMWARE_TOO_LARGE" else 400
    return HTTPException(status_code=status_code, detail={"error_code": code})


@router.get("/check-update", response_model=UpdateManifestResponse)
async def check_update():
    """SmartBoard checks for available updates. Unauthenticated (boards call without token)."""
    manifest = await BoardUpdateService.get_latest_manifest()
    if not manifest:
        raise HTTPException(status_code=404, detail="No updates available")
    return manifest


@router.get("/download-update/{filename}")
async def download_update(filename: str):
    """Download an installer update file. Unauthenticated (boards download without token)."""
    file_path = await BoardUpdateService.get_update_file(filename)
    if not file_path:
        raise HTTPException(status_code=404, detail="Update file not found")
    return FileResponse(
        path=file_path,
        media_type="application/octet-stream",
        filename=filename,
    )


@router.post("/upload-update", response_model=UpdateUploadResponse)
async def upload_update(
    version: str = Form(...),
    release_notes: str = Form(""),
    force: bool = Form(True),
    rollout_percentage: int = Form(100),
    file: UploadFile = File(...),
    ctx: AuthContext = Depends(
        authorize(permissions=[Permission.SMARTBOARD_MANAGE])
    ),
    flutter_version: str = Form(""),
):
    """Admin uploads a new SmartBoard installer update.

    Requires ``smartboard:manage``. The uploaded installer is served to
    every board in every tenant, so this must not be reachable by an
    ordinary authenticated user of a SMARTBOARD-enabled tenant.

    CI usage:
      curl -X POST ${SERVER_URL}/api/v1/board/upload-update \\
        -H "Authorization: Bearer <admin-token>" \\
        -F "version=5.5.0.12" \\
        -F "flutter_version=5.5.0+12" \\
        -F "release_notes=Auto-deploy from commit abc123" \\
        -F "force=true" \\
        -F "rollout_percentage=100" \\
        -F "file=@IntelliAttendSmartBoard-5.5.0.12-Setup.exe"
    """
    content = await _read_firmware_capped(file)
    sha256 = hashlib.sha256(content).hexdigest()

    try:
        await BoardUpdateService.upload_update(
            version=version,
            installer_content=content,
            sha256=sha256,
            release_notes=release_notes,
            flutter_version=flutter_version,
            force=force,
            rollout_percentage=rollout_percentage,
            filename=file.filename,
        )
    except ValueError as exc:
        raise _firmware_http_error(exc) from exc

    logger.info(
        "Update v%s uploaded by admin %s (sha256=%s, rollout=%d%%)",
        version,
        ctx.user_id,
        sha256[:16],
        rollout_percentage,
    )

    return UpdateUploadResponse(
        success=True,
        version=version,
        message=f"Update v{version} uploaded successfully",
    )


@router.get("/versions")
async def list_versions():
    """List all uploaded installer files."""
    return await BoardUpdateService.list_versions()


@router.post("/ci-upload", response_model=UpdateUploadResponse)
async def ci_upload_update(
    version: str = Form(...),
    release_notes: str = Form(""),
    commit_hash: str = Form(""),
    force: bool = Form(True),
    rollout_percentage: int = Form(100),
    file: UploadFile = File(...),
    x_deploy_key: str = Header(None),
    flutter_version: str = Form(""),
):
    """CI/CD upload endpoint — authenticated via deploy key (no Firebase needed).

    Set DEPLOY_KEY environment variable on the server. GitHub Actions sends
    the same key via X-Deploy-Key header.
    """
    expected_key = os.environ.get("DEPLOY_KEY")
    if not expected_key:
        logger.error("CI upload rejected — DEPLOY_KEY env var is not set")
        raise HTTPException(status_code=503, detail="CI upload not configured")
    if x_deploy_key != expected_key:
        raise HTTPException(status_code=401, detail="Invalid deploy key")

    try:
        content = await _read_firmware_capped(file)
        sha256 = hashlib.sha256(content).hexdigest()

        await BoardUpdateService.upload_update(
            version=version,
            installer_content=content,
            sha256=sha256,
            release_notes=release_notes,
            commit_hash=commit_hash,
            flutter_version=flutter_version,
            force=force,
            rollout_percentage=rollout_percentage,
            filename=file.filename,
        )
    except HTTPException:
        raise
    except ValueError as e:
        raise _firmware_http_error(e) from e
    except ConnectionError as e:
        logger.error("CI upload failed — connection error: %s", e)
        raise HTTPException(status_code=503, detail=f"Database connection error: {e}")
    except TimeoutError as e:
        logger.error("CI upload failed — timeout: %s", e)
        raise HTTPException(status_code=503, detail=f"Upload timed out: {e}")
    except OSError as e:
        logger.error("CI upload failed — filesystem error: %s", e)
        raise HTTPException(status_code=500, detail=f"Filesystem error: {e}")
    except Exception as e:
        logger.error("CI upload failed — unexpected error: %s", e, exc_info=True)
        raise HTTPException(status_code=500, detail=f"Upload failed: {e}")

    logger.info(
        "CI upload v%s (sha256=%s, commit=%s, rollout=%d%%)",
        version,
        sha256[:16],
        commit_hash[:8] if commit_hash else "none",
        rollout_percentage,
    )

    return UpdateUploadResponse(
        success=True,
        version=version,
        message=f"Update v{version} uploaded via CI",
    )
