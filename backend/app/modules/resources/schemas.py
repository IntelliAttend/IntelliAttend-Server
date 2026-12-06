from datetime import datetime

from pydantic import BaseModel, Field


class ResourceUploadRequest(BaseModel):
    scope: str = Field(default="faculty_private", alias="scope")
    allowed_sections: list[str] | None = Field(default=None, alias="allowedSections")


class ResourceUploadResponse(BaseModel):
    success: bool
    resource_id: str | None = None
    dedup: bool = False
    error: str | None = None


class ResourceItem(BaseModel):
    id: str
    institution_id: str
    faculty_id: str
    file_name: str
    file_size: int
    mime_type: str
    sha256_hash: str
    scope: str
    allowed_sections: list[str]
    security_status: str
    is_active: bool
    created_at: str | None = None
    can_delete: bool = False
    can_toggle: bool = False
    board_visible: bool = False
    board_render_kind: str = "download"


class BoardVisibilityRequest(BaseModel):
    enabled: bool


class BoardVisibleItem(BaseModel):
    resource_id: str
    artifact_id: str | None = None
    file_name: str
    mime_type: str
    board_render_kind: str
    sha256_hash: str
    size_bytes: int
    faculty_id: str
    version: str | None = None


class PresignedUrlResponse(BaseModel):
    success: bool
    url: str | None = None
    resource_id: str | None = None
    file_name: str | None = None
    mime_type: str | None = None
    expires_in: int | None = None
    error: str | None = None


class ResourceActionResponse(BaseModel):
    success: bool
    error: str | None = None


class PushToSessionRequest(BaseModel):
    session_id: str


class PushToSectionRequest(BaseModel):
    section_id: str


class PushResponse(BaseModel):
    success: bool
    broadcast_count: int = 0
    error: str | None = None
