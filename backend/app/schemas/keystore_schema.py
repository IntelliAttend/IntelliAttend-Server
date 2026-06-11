from pydantic import BaseModel, Field, field_validator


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
        description="[Legacy] Single monotonic clock reading. Ignored if monotonic_anchor_samples is provided.",
    )
    monotonic_anchor_samples: list[int] | None = Field(
        default=None, min_length=3, max_length=5,
        description="3-5 monotonic clock readings taken ~1s apart. Server takes the median for a robust anchor. Preferred over monotonic_anchor_ms.",
    )

    @field_validator("monotonic_anchor_samples")
    @classmethod
    def _validate_samples_strictly_increasing(cls, v: list[int] | None) -> list[int] | None:
        if v is None:
            return v
        for i in range(1, len(v)):
            if v[i] <= v[i - 1]:
                raise ValueError(
                    f"monotonic_anchor_samples must be strictly increasing — "
                    f"sample[{i}] ({v[i]}) <= sample[{i - 1}] ({v[i - 1]})"
                )
        return v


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
