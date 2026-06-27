from pydantic import BaseModel


class StudentResourceItem(BaseModel):
    id: str
    faculty_id: str
    file_name: str
    file_size: int
    mime_type: str
    scope: str
    security_status: str
    created_at: str | None = None


class StudentResourceDetail(BaseModel):
    id: str
    faculty_id: str
    file_name: str
    file_size: int
    mime_type: str
    sha256_hash: str
    scope: str
    security_status: str
    created_at: str | None = None


class StudentPresignedUrlResponse(BaseModel):
    success: bool
    url: str | None = None
    resource_id: str | None = None
    file_name: str | None = None
    mime_type: str | None = None
    expires_in: int | None = None
    error: str | None = None
