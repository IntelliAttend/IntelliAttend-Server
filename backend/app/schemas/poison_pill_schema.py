from pydantic import BaseModel, Field


class PoisonPillRequest(BaseModel):
    roll_number: str = Field(
        ..., description="Student roll number / user ID — identifies the account to lock"
    )
    device_id: str = Field(
        ..., description="The device's stable hardware identifier (same as device_fingerprint)"
    )
    reason: str = Field(
        ..., description="Reason for compromise detection: e.g. 'Root signature detected', 'APK tamper detected', 'Frida hook detected'"
    )
    monotonic_timestamp_ms: int = Field(
        ..., description="Device monotonic clock value (ms) at the moment tamper was detected"
    )
    nonce_or_pill_id: str = Field(
        ..., description="Unique pill identifier — prevents replay. Format: 'pill_<uuid>'"
    )
    signature: str = Field(
        ...,
        description="ECDSA signature (hex-encoded, DER format) of the canonical pill payload. "
        "The signed payload is: 'roll_number|device_id|reason|monotonic_timestamp_ms|nonce_or_pill_id' "
        "This signature is created BEFORE the keystore keys are burned.",
    )


class PoisonPillResponse(BaseModel):
    status: str = Field(..., pattern="^(accepted|already_processed|rejected)$")
    message: str = ""
