"""Response contracts for the artifact API."""

from pydantic import BaseModel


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
