from datetime import datetime

from pydantic import BaseModel, Field


class GeoPoint(BaseModel):
    latitude: float = Field(..., ge=-90, le=90)
    longitude: float = Field(..., ge=-180, le=180)


class RoomCreate(BaseModel):
    room_number: str
    block_id: str
    floor: int
    capacity: int

    # Physical Trusted Anchors
    latitude: float = Field(..., ge=-90, le=90)
    longitude: float = Field(..., ge=-180, le=180)
    gps_tolerance_meters: float = 20.0

    smartboard_id: str | None = None


class RoomResponse(RoomCreate):
    room_id: str
    tenant_id: str
    is_locked: bool
    created_at: datetime
    last_calibrated_at: datetime


class FingerprintSubmission(BaseModel):
    """Data submitted by Super Admin's device while standing in the room"""

    gps_latitudes: list[float]
    gps_longitudes: list[float]
