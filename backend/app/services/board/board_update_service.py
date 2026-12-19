import re
import struct

_VERSION_RE = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+$")
MAX_FIRMWARE_BYTES = 20 * 1024 * 1024

import hashlib
import json
import logging
import os
import re
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select

from app.core import redis as redis_core
from app.core.database import get_session_factory
from app.core.tenancy.repository import scope_select
from app.models.board_config import BoardConfig

logger = logging.getLogger(__name__)

UPDATE_DIR = Path("updates")
STATIC_SMARTBOARD_DIR = Path(os.environ.get("SMARTBOARD_STATIC_DIR", "/app/static/smartboard"))
LATEST_JSON = UPDATE_DIR / "latest.json"


def ensure_dirs() -> None:
    """Create required directories on startup."""
    try:
        UPDATE_DIR.mkdir(parents=True, exist_ok=True)
        STATIC_SMARTBOARD_DIR.mkdir(parents=True, exist_ok=True)
    except (PermissionError, OSError):
        logger.warning(
            "Cannot create %s or %s — bind-mounted dirs owned by different user",
            UPDATE_DIR,
            STATIC_SMARTBOARD_DIR,
        )


ensure_dirs()


class BoardUpdateService:
    @staticmethod
    async def get_latest_manifest() -> dict | None:
        """Get the latest update manifest — DB is canonical, filesystem is fallback."""
        try:
            factory = get_session_factory()
            async with factory() as session:
                stmt = (
                    scope_select(select(BoardConfig), BoardConfig)
                    .where(
                        BoardConfig.board_id.is_(None),
                        BoardConfig.institution_id.is_(None),
                        BoardConfig.force_update.isnot(None),
                    )
                    .order_by(BoardConfig.config_version.desc())
                    .limit(1)
                )
                row = (await session.execute(stmt)).scalar_one_or_none()
                if row and row.force_update:
                    manifest: dict[str, Any] = row.force_update
                    return manifest
        except Exception as e:
            logger.warning("Failed to read manifest from DB: %s", e)

        if LATEST_JSON.exists():
            try:
                with open(LATEST_JSON) as f:
                    return json.load(f)  # type: ignore[no-any-return]
            except Exception as e:
                logger.error("Failed to read update manifest: %s", e)

        return None

    @staticmethod
    def _to_flutter_version(version: str, flutter_version: str = "") -> str:
        """Convert a dots-version (5.5.0.12) to Flutter format (5.5.0+12).
        If flutter_version is already provided, use it directly.
        """
        if flutter_version and "+" in flutter_version:
            return flutter_version
        if "+" in version:
            return version
        parts = version.rsplit(".", 1)
        if len(parts) == 2 and parts[1].isdigit() and parts[0].count(".") >= 2:
            return f"{parts[0]}+{parts[1]}"
        return version

    @staticmethod
    def store_installer(version: str, installer_content: bytes) -> str:
        """Write the installer to disk (updates dir + static mirror).

        Storing is separate from applying: staged releases store their file
        here without touching the live manifest, so nothing reaches boards
        until an operator activates the release.
        """
        # The version comes from the uploader, so it must be a plain version
        # token — never a path (CodeQL py/path-injection). The on-disk
        # filename is derived from the content hash, not from user input at
        # all; discovery (glob by prefix/suffix + newest mtime) is unaffected.
        if not re.fullmatch(r"[0-9A-Za-z][0-9A-Za-z.\-+]{0,31}", version or ""):
            raise ValueError(f"Invalid firmware version: {version!r}")

        UPDATE_DIR.mkdir(parents=True, exist_ok=True)

        digest = hashlib.sha256(installer_content).hexdigest()[:16]
        installer_filename = f"IntelliAttendSmartBoard-{digest}-Setup.exe"
        installer_path = UPDATE_DIR / installer_filename
        with open(installer_path, "wb") as f:
            f.write(installer_content)

        # Also copy to static/smartboard/ so the Admin Panel download page
        # always serves the latest version.
        try:
            STATIC_SMARTBOARD_DIR.mkdir(parents=True, exist_ok=True)
            static_path = STATIC_SMARTBOARD_DIR / installer_filename
            shutil.copy2(installer_path, static_path)
            logger.info("Copied installer to %s", static_path)
        except Exception as e:
            logger.warning("Failed to copy installer to static dir: %s", e)
        return installer_filename

    @staticmethod
    async def apply_manifest(manifest: dict, audit_event_ids: list[str] | None = None) -> None:
        """Make a manifest the live global update manifest.

        Writes the DB force_update row (the canonical source boards read),
        busts board-config caches, and mirrors to latest.json.
        """
        from app.services.board.board_config_service import BoardConfigService

        await BoardConfigService.set_force_update(
            institution_id=None,
            board_id=None,
            update=manifest,
            audit_event_ids=audit_event_ids,
        )

        if redis_core.redis_client:
            try:
                keys = await redis_core.redis_client.keys("board:config:*")
                if keys:
                    await redis_core.redis_client.delete(*keys)
                    logger.info("Busted %d board config cache entries", len(keys))
            except Exception as e:
                logger.warning("Failed to bust Redis cache: %s", e)

        with open(LATEST_JSON, "w") as f:
            json.dump(manifest, f, indent=2)

    @staticmethod
    async def upload_update(
        version: str,
        installer_content: bytes,
        sha256: str,
        release_notes: str = "",
        commit_hash: str = "",
        force: bool = True,
        rollout_percentage: int = 100,
        flutter_version: str = "",
        filename: str | None = None,
    ) -> dict:
        """Upload a new update version. Stores installer on disk and manifest in DB.
        `version` is the 4-part dots format (5.5.0.12) used for filenames.
        `flutter_version` is the 3+1-part format (5.5.0+12) used for SmartBoard manifest.
        """
        BoardUpdateService.store_installer(version, installer_content)

        now = datetime.now(UTC)
        # Default to local, never silently to production.
        base_url = os.environ.get("SERVER_PUBLIC_URL", "http://localhost:8000")
        download_url = f"{base_url}/api/v1/board/download/latest"

        minimum_version = BoardUpdateService._to_flutter_version(version, flutter_version)

        manifest = {
            "minimum_version": minimum_version,
            "download_url": download_url,
            "sha256": sha256,
            "commit_hash": commit_hash,
            "force": force,
            "rollout_percentage": rollout_percentage,
            "release_notes": release_notes,
            "published_at": now.isoformat(),
        }

        await BoardUpdateService.apply_manifest(manifest)

        logger.info("Update uploaded: v%s (sha256=%s)", version, sha256[:16])
        return manifest

    @staticmethod
    async def get_update_file(filename: str) -> Path | None:
        """Get path to an uploaded installer file by directory-scan match.

        The returned path always comes from listing UPDATE_DIR itself, never
        from joining user input onto a base path.
        """
        if Path(filename).name != filename or not UPDATE_DIR.exists():
            return None
        base = UPDATE_DIR.resolve()
        for entry in UPDATE_DIR.iterdir():
            if entry.name != filename or not entry.is_file():
                continue
            # SECURITY-006: defence in depth — even if the directory listing
            # is ever replaced by a join, the result must stay under UPDATE_DIR.
            if not entry.resolve().is_relative_to(base):
                return None
            return entry
        return None

    @staticmethod
    async def list_versions() -> list[dict]:
        """List all uploaded installer versions on disk."""
        if not UPDATE_DIR.exists():
            return []

        versions = []
        for f in UPDATE_DIR.glob("*.exe"):
            if f.name.startswith("IntelliAttendSmartBoard-"):
                versions.append(
                    {
                        "filename": f.name,
                        "size": f.stat().st_size,
                        "uploaded_at": datetime.fromtimestamp(f.stat().st_mtime, UTC).isoformat(),
                    }
                )
        return versions


def validate_version_token(version: str) -> str:
    """Return the version if it is a safe token, else raise ValueError."""
    if not version or len(version) > 32 or not _VERSION_RE.match(version) or ".." in version:
        raise ValueError("INVALID_VERSION")
    return version


def validate_firmware_content(content: bytes, filename: str | None = None) -> None:
    """Content-level firmware validation (PE/MZ signature, size)."""
    if filename is not None and not filename.lower().endswith(".exe"):
        raise ValueError("INVALID_FIRMWARE_TYPE")
    if not content:
        raise ValueError("FIRMWARE_EMPTY")
    if len(content) > MAX_FIRMWARE_BYTES:
        raise ValueError("FIRMWARE_TOO_LARGE")
    if len(content) < 64 or content[:2] != b"MZ":
        raise ValueError("INVALID_FIRMWARE_TYPE")
    (e_lfanew,) = struct.unpack_from("<I", content, 0x3C)
    if e_lfanew <= 0 or e_lfanew + 4 > len(content):
        raise ValueError("INVALID_FIRMWARE_TYPE")
    if content[e_lfanew : e_lfanew + 4] != b"PE\x00\x00":
        raise ValueError("INVALID_FIRMWARE_TYPE")
