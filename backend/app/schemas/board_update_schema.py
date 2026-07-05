from pydantic import BaseModel
from typing import Optional

class UpdateManifestResponse(BaseModel):
    latest_version: str
    download_url: str
    sha256: str
    release_date: str
    force: bool = False
    minimum_version: str
    release_notes: Optional[str] = None

class UpdateUploadResponse(BaseModel):
    success: bool
    version: str
    message: str
