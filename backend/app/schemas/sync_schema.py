"""Offline Sync Schemas — Batch upload of student scans."""

from pydantic import BaseModel, Field


class SyncScanItem(BaseModel):
    """A single offline scan payload — mirrors ScanV2Request fields.

    The mobile app stores these locally while offline and submits them
    as a batch when connectivity is restored.
    """

    local_scan_id: str = Field(..., description="Client-generated UUID for dedup")
    session_id: str
    student_id: str | None = None
    qr_token: str
    gps_lat: float
    gps_lng: float
    device_fingerprint: str
    is_mocked: bool = False
    is_rooted: bool = False
    signature: str | None = None
    signed_payload_string: str | None = None
    nonce: str | None = None
    platform: str | None = None
    monotonic_timestamp_ms: int | None = None
    reboot_seq: int | None = None
    client_timestamp_ms: int | None = None


class BatchSyncRequest(BaseModel):
    """Array of offline scans captured by the student's device."""

    scans: list[SyncScanItem] = Field(
        ..., min_length=1, max_length=50,
        description="Offline scans to process (1–50 per batch).",
    )


class SyncScanResult(BaseModel):
    """Per-scan outcome from the sync endpoint."""

    local_id: str
    status: str
    trust_score: int = 0
    message: str = ""


class BatchSyncResponse(BaseModel):
    """Aggregated sync result."""

    results: list[SyncScanResult]
