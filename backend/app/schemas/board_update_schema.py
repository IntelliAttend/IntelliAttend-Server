from typing import Optional

from pydantic import BaseModel


class UpdateManifestResponse(BaseModel):
    minimum_version: str
    download_url: str
    sha256: str
    force: bool = False
    rollout_percentage: int = 100
    release_notes: str | None = None
    published_at: str | None = None


class UpdateUploadResponse(BaseModel):
    success: bool
    version: str
    message: str
