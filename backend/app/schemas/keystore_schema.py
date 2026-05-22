from pydantic import BaseModel, Field


class KeystoreEnrollRequest(BaseModel):
    public_key_der: str = Field(
        ...,
        description="Base64-encoded DER SubjectPublicKeyInfo (the public half of the hardware-bound keypair)",
    )
    attestation_blob: str = Field(
        ...,
        description="Base64-encoded attestation object. Android: X.509 certificate chain from KeyStore.setAttestationChallenge(). iOS: App Attest attestation object.",
    )
    platform: str = Field(
        ..., pattern="^(android|ios)$",
        description="Mobile OS: 'android' or 'ios' — determines attestation verification strategy",
    )
    device_id: str = Field(..., description="The device's stable hardware identifier")
    device_fingerprint: str = Field(
        ..., description="SHA-256 hardware fingerprint, same as device_fingerprint in scan requests"
    )
    monotonic_anchor_ms: int = Field(
        ...,
        description="Current value of the device's monotonic clock (SystemClock.elapsedRealtime() on Android, mach_absolute_time() on iOS) at enrollment time, in milliseconds",
    )


class KeystoreEnrollResponse(BaseModel):
    status: str = Field(..., pattern="^(enrolled|already_enrolled)$")
    key_id: str = Field(..., description="Firestore document ID for the enrolled key")
    message: str = ""
    enrolled_at: int = Field(..., description="Server timestamp (ms since epoch) of enrollment")


class KeystoreStatusResponse(BaseModel):
    enrolled: bool
    platform: str | None = None
    device_id: str | None = None
    enrolled_at: int | None = None
    attestation_verified: bool | None = None
    message: str = ""


class CanonicalPayload(BaseModel):
    session_id: str
    roll_number: str
    nonce: str
    lat: float
    lng: float
    monotonic_timestamp_ms: int
    platform: str

    def canonical_string(self) -> str:
        lng = f"{self.lng:.6f}"
        lat = f"{self.lat:.6f}"
        return f"{self.session_id}|{self.roll_number}|{self.nonce}|{lat}|{lng}|{self.monotonic_timestamp_ms}|{self.platform}"
