from datetime import datetime

from pydantic import BaseModel, Field


class GeoPoint(BaseModel):
    latitude: float = Field(..., ge=-90, le=90)
    longitude: float = Field(..., ge=-180, le=180)


class WifiFingerprint(BaseModel):
    ssid: str
    bssid: str = Field(..., pattern="^([0-9A-Fa-f]{2}[:-]){5}([0-9A-Fa-f]{2})$")
    signal_strength: int = Field(..., le=0, ge=-100)  # RSSI


class BleBeacon(BaseModel):
    uuid: str
    major: int
    minor: int
    rssi_at_1m: int = Field(..., le=0, ge=-100)


class RoomCreate(BaseModel):
    room_number: str
    block_id: str
    floor: int
    capacity: int

    # Physical Trusted Anchors
    latitude: float = Field(..., ge=-90, le=90)
    longitude: float = Field(..., ge=-180, le=180)
    gps_tolerance_meters: float = 20.0

    wifi_bssids: list[str] = Field(default_factory=list)
    wifi_ssids: list[str] = Field(default_factory=list)
    ble_uuids: list[str] = Field(default_factory=list)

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
    wifi_bssids: list[str]
    wifi_ssids: list[str]
    ble_uuids: list[str]
