"""Response contracts for the artifact API."""

from pydantic import BaseModel, Field


class ArtifactOut(BaseModel):
    artifact_id: str
    kind: str
    entity_type: str
    entity_id: str | None
    file_name: str
    mime: str
    size_bytes: int
    sha256: str
    security_status: str
    created_at: str


class ArtifactUploadOut(BaseModel):
    artifact_id: str
    sha256: str
    security_status: str
    size_bytes: int


class ArtifactUrlOut(BaseModel):
    url: str
    expires_in: int


class ArtifactListOut(BaseModel):
    items: list[ArtifactOut]


class CaptureCodeOut(BaseModel):
    artifact_id: str
    code: str
    expires_at: str
    kind: str
    file_name: str


class CaptureRedeemRequest(BaseModel):
    code: str = Field(..., min_length=6, max_length=16)
    entity_type: str | None = None
    entity_id: str | None = None


class CaptureRedeemOut(BaseModel):
    artifact_id: str
    bound: bool
    entity_type: str | None
    entity_id: str | None
