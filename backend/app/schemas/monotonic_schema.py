from pydantic import BaseModel, Field


class MonotonicAnchorData(BaseModel):
    server_time_anchor_ms: int = Field(
        ..., description="Server UTC timestamp (ms) when the anchor was recorded"
    )
    monotonic_anchor_ms: int = Field(
        ..., description="Device monotonic clock value (ms) at anchor time"
    )
    platform: str = Field(..., pattern="^(android|ios)$")
    reboot_seq: int = Field(
        ..., ge=1, description="Monotonic reboot counter. Incremented each time the device reboots."
    )
    anchored_at: int = Field(
        ..., description="Server timestamp (ms) when this anchor was created"
    )
    last_monotonic_seen: int = Field(
        ..., description="Highest monotonic timestamp observed from this device"
    )


class MonotonicVerificationResult(BaseModel):
    valid: bool
    drift_ms: float
    tolerance_ms: float
    reboot_detected: bool
    message: str = ""
