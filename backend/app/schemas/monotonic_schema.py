from pydantic import BaseModel, Field


class MonotonicAnchorData(BaseModel):
    server_time_anchor_ms: int = Field(
        ..., description="Server UTC timestamp (ms) when the anchor was recorded"
    )
    server_monotonic_anchor_ms: int = Field(
        ..., description="Server monotonic clock value (time.monotonic_ns() // 1_000_000) at anchor time — decouples drift math from NTP jitter"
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
    last_server_mono_seen: int = Field(
        ..., description="Server monotonic time when last_monotonic_seen was recorded — enables per-interval rate ratio computation"
    )


class DriftTrend(BaseModel):
    mean_ms: float = 0.0
    std_ms: float = 0.0
    slope_ms_per_scan: float = 0.0
    flags: list[str] = []


class MonotonicVerificationResult(BaseModel):
    valid: bool
    verdict: str = "pass"
    drift_ms: float
    tolerance_ms: float
    reboot_detected: bool
    rate_ratio: float = 1.0
    trend: DriftTrend = DriftTrend()
    message: str = ""
