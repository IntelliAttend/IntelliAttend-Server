"""Transport domain schemas — bus attendance MVP (docs/PROTOCOL.md)."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.core.time import validate_client_epoch


def _bounded_epoch(value: int | None) -> int | None:
    """Device epochs are bounded against server receipt at validation time."""
    validate_client_epoch(value)
    return value


class DeviceLoginRequest(BaseModel):
    device_uid: str = Field(min_length=4, max_length=48)
    pairing_secret: str = Field(min_length=1, max_length=255)


class DeviceLoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int  # seconds
    device_uid: str


class TapRequest(BaseModel):
    card_uid: str = Field(
        min_length=4,
        max_length=32,
        pattern=r"^[0-9A-F]{4,32}$",  # normalised uppercase hex, UID only
    )
    # 0/absent = unsynced device (NTP not yet heard). Server never trusts
    # an unsynced device clock (AGENTS rule 3, migrations 0040/0041).
    detected_at_utc: int | None = Field(default=None, ge=0, le=4102444800)
    device_generated_at_ms: int | None = Field(default=None, ge=0)

    @field_validator("detected_at_utc")
    @classmethod
    def _check_detected_epoch(cls, value: int | None) -> int | None:
        return _bounded_epoch(value)
    # Phone-filled geotag at relay time (same bounded-skew posture as
    # the UTC fill: the phone stamps what it knows when it knows it).
    lat: float | None = Field(default=None, ge=-90, le=90)
    lng: float | None = Field(default=None, ge=-180, le=180)


class TapResponse(BaseModel):
    status: Literal["boarded", "alighted", "duplicate"]
    card_uid: str
    direction: Literal["IN", "OUT"]
    trip_id: int
    boarding_id: int


class PositionRequest(BaseModel):
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)
    speed_kph: float | None = Field(default=None, ge=0, le=250)
    hdop: float | None = Field(default=None, ge=0, le=50)
    sats: int | None = Field(default=None, ge=0, le=64)
    recorded_at_utc: int | None = Field(default=None, ge=0, le=4102444800)

    @field_validator("recorded_at_utc")
    @classmethod
    def _check_recorded_epoch(cls, value: int | None) -> int | None:
        return _bounded_epoch(value)


class PositionAccepted(BaseModel):
    trip_id: int
    recorded_at_utc: datetime | None  # echo of device time when provided


class TapEventOut(BaseModel):
    """One geotagged tap event for the companion map view."""

    id: int
    trip_id: int
    card_uid: str
    direction: Literal["IN", "OUT"]
    lat: float | None
    lng: float | None
    detected_at_utc: datetime | None
    received_at: datetime


class TrackPointOut(BaseModel):
    """One phone-GPS position for the route polyline."""

    lat: float
    lng: float
    speed_kph: float | None
    received_at: datetime
