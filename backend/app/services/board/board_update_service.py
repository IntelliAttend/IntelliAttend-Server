import hashlib
import json
import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

UPDATE_DIR = Path("updates")
LATEST_JSON = UPDATE_DIR / "latest.json"

class BoardUpdateService:
    
    @staticmethod
    async def get_latest_manifest() -> Optional[dict]:
        """Get the latest update manifest."""
        if not LATEST_JSON.exists():
            return None
        try:
            with open(LATEST_JSON, "r") as f:
                return json.load(f)
        except Exception as e:
            logger.error(f"Failed to read update manifest: {e}")
            return None
    
    @staticmethod
    async def upload_update(
        version: str,
        msi_content: bytes,
        sha256: str,
        release_notes: str = "",
        force: bool = True
    ) -> dict:
        """Upload a new update version."""
        UPDATE_DIR.mkdir(exist_ok=True)
        
        msi_filename = f"intelliattend_smartboard-{version}.msi"
        msi_path = UPDATE_DIR / msi_filename
        with open(msi_path, "wb") as f:
            f.write(msi_content)
        
        manifest = {
            "latest_version": version,
            "download_url": f"/api/v1/board/download-update/{msi_filename}",
            "sha256": sha256,
            "release_date": datetime.now(UTC).isoformat(),
            "force": force,
            "minimum_version": version,
            "release_notes": release_notes
        }
        
        with open(LATEST_JSON, "w") as f:
            json.dump(manifest, f, indent=2)
        
        logger.info(f"Update uploaded: v{version}")
        return manifest
    
    @staticmethod
    async def get_update_file(filename: str) -> Optional[Path]:
        """Get path to update file."""
        file_path = UPDATE_DIR / filename
        if file_path.exists():
            return file_path
        return None
    
    @staticmethod
    async def list_versions() -> list[dict]:
        """List all uploaded versions."""
        if not UPDATE_DIR.exists():
            return []
        
        versions = []
        for f in UPDATE_DIR.glob("*.msi"):
            versions.append({
                "filename": f.name,
                "size": f.stat().st_size,
                "uploaded_at": datetime.fromtimestamp(f.stat().st_mtime, UTC).isoformat()
            })
        return versions
