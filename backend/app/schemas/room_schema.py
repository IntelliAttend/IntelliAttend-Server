"""
Room/Classroom Schemas - Enhanced with Full Spatial Hierarchy
Replaces flat location model with proper Campus → Building → Floor → Room hierarchy
"""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from app.schemas.campus_schema import Coordinate


class RoomType(str):
    """Room type constants"""

    CLASSROOM = "CLASSROOM"
    LAB = "LAB"
    LECTURE_HALL = "LECTURE_HALL"
    SEMINAR_ROOM = "SEMINAR_ROOM"
    STAFF_ROOM = "STAFF_ROOM"
    OFFICE = "OFFICE"
    LIBRARY = "LIBRARY"
    OTHER = "OTHER"


class RoomBase(BaseModel):
    """Base room attributes"""

    room_number: str = Field(
        ..., min_length=1, max_length=50, description="Room number (e.g., '4114', '302')"
    )
    name: str | None = Field(None, max_length=200, description="Room name or description")
    room_type: str = Field(default=RoomType.CLASSROOM, description="Type of room")
    capacity: int = Field(..., ge=0, le=500, description="Maximum occupancy")
    description: str | None = Field(None, max_length=500)
    status: str = Field(default="ACTIVE", pattern="^(ACTIVE|INACTIVE|MAINTENANCE)$")


class RoomCreate(RoomBase):
    """Schema for creating a new room"""

    room_id: str = Field(
        ...,
        min_length=3,
        max_length=50,
        pattern="^[a-z0-9_]+$",
        description="Unique room identifier (e.g., 'room_4114')",
    )

    # CRITICAL: Full hierarchy references
    floor_id: str = Field(..., description="Parent floor ID")
    building_id: str = Field(..., description="Parent building ID (for quick lookups)")
    campus_id: str = Field(..., description="Parent campus ID (for quick lookups)")

    # GPS Configuration
    latitude: float | None = Field(None, ge=-90, le=90, description="Room center latitude")
    longitude: float | None = Field(None, ge=-180, le=180, description="Room center longitude")
    gps_override_radius: int | None = Field(
        None, ge=10, le=100, description="GPS tolerance radius for this room (meters)"
    )

    # Legacy fields for backward compatibility
    assigned_section: str | None = Field(
        None, description="Default section assigned to this room"
    )
    lab_name: str | None = Field(None, description="Lab name if room_type is LAB")


class RoomUpdate(BaseModel):
    """Schema for updating room"""

    room_number: str | None = Field(None, min_length=1, max_length=50)
    name: str | None = None
    room_type: str | None = None
    capacity: int | None = Field(None, ge=0, le=500)
    description: str | None = None
    latitude: float | None = Field(None, ge=-90, le=90)
    longitude: float | None = Field(None, ge=-180, le=180)
    gps_override_radius: int | None = Field(None, ge=10, le=100)
    assigned_section: str | None = None
    status: str | None = Field(None, pattern="^(ACTIVE|INACTIVE|MAINTENANCE)$")


class RoomResponse(RoomBase):
    """Room with full metadata for API responses"""

    room_id: str
    floor_id: str
    building_id: str
    campus_id: str
    latitude: float | None = None
    longitude: float | None = None
    gps_override_radius: int | None = None
    assigned_section: str | None = None
    lab_name: str | None = None

    # Enriched metadata
    wifi_count: int | None = Field(0, description="Number of registered Wi-Fi APs")
    ble_count: int | None = Field(0, description="Number of registered BLE beacons")
    session_count: int | None = Field(0, description="Active sessions in this room")

    created_at: datetime | None = None
    updated_at: datetime | None = None


class RoomWithInfrastructure(RoomResponse):
    """
    Room response with complete infrastructure details.
    Used for calibration and admin dashboards.
    """

    wifi_aps: list[dict[str, Any]] | None = Field(
        default_factory=list, description="Registered Wi-Fi APs"
    )
    ble_beacons: list[dict[str, Any]] | None = Field(
        default_factory=list, description="Registered BLE beacons"
    )
    calibration_active: bool | None = Field(
        False, description="Whether calibration mode is enabled"
    )
    calibration_data: dict[str, Any] | None = Field(
        None, description="Latest calibration results"
    )


# ============================================================================
# CALIBRATION SCHEMAS
# ============================================================================


class CalibrationSample(BaseModel):
    """Single calibration signal sample"""

    timestamp: datetime = Field(default_factory=datetime.utcnow)
    signal_type: str = Field(..., pattern="^(WIFI|BLE|GPS)$", description="Type of signal")
    identifier: str = Field(..., description="BSSID, UUID, or 'gps'")
    rssi: int | None = Field(None, description="Signal strength (dBm) for Wi-Fi/BLE")
    distance: float | None = Field(None, description="Distance error (meters) for GPS")
    accuracy: float | None = Field(None, description="Reported accuracy for GPS")
    student_id: str | None = Field(None, description="Student who generated this sample")


class CalibrationSession(BaseModel):
    """Calibration session for a room"""

    calibration_id: str | None = Field(None, description="Auto-generated calibration ID")
    room_id: str = Field(..., description="Room being calibrated")
    started_by: str = Field(..., description="Admin user who started calibration")
    started_at: datetime = Field(default_factory=datetime.utcnow)
    ended_at: datetime | None = None
    status: str = Field(default="ACTIVE", pattern="^(ACTIVE|COMPLETED|CANCELLED)$")

    # Collected samples
    samples: list[CalibrationSample] = Field(
        default_factory=list, description="Signal samples collected"
    )
    sample_count: int = Field(default=0, description="Total samples collected")

    # Suggested thresholds (computed from samples)
    suggested_wifi_rssi_min: int | None = Field(
        None, description="Suggested Wi-Fi RSSI minimum (dBm)"
    )
    suggested_ble_rssi_min: int | None = Field(
        None, description="Suggested BLE RSSI minimum (dBm)"
    )
    suggested_gps_radius: int | None = Field(None, description="Suggested GPS radius (meters)")

    # Notes
    notes: str | None = Field(None, max_length=1000, description="Calibration notes")


class CalibrationDataResponse(BaseModel):
    """Response for calibration data analytics"""

    room_id: str
    calibration_active: bool
    latest_session: CalibrationSession | None = None
    historical_sessions: list[CalibrationSession] | None = Field(
        default_factory=list, description="Past calibration sessions"
    )
    total_sessions: int = Field(default=0)

    # Analytics
    wifi_rssi_range: dict[str, int] | None = Field(None, description="Min/max RSSI observed")
    ble_rssi_range: dict[str, int] | None = None
    gps_accuracy_range: dict[str, float] | None = None


# ============================================================================
# TRUST THRESHOLD CONFIGURATION
# ============================================================================


class TrustThresholdConfig(BaseModel):
    """
    Configurable trust thresholds per location or global.
    Overrides hardcoded values in trust_engine.py
    """

    config_id: str | None = Field(None, description="Auto-generated config ID")
    scope: str = Field(
        ..., pattern="^(GLOBAL|CAMPUS|BUILDING|ROOM)$", description="Scope of this configuration"
    )
    entity_id: str | None = Field(None, description="ID of campus/building/room if scoped")

    # Trust score thresholds
    trust_score_accept: int = Field(
        default=70, ge=0, le=100, description="Minimum score to auto-accept (FR-BE-06)"
    )
    trust_score_flag: int = Field(
        default=50, ge=0, le=100, description="Minimum score to accept with flag"
    )

    # Signal-specific thresholds
    gps_geofence_radius_meters: int | None = Field(None, ge=10, le=1000)
    gps_max_accuracy_meters: int | None = Field(None, ge=5, le=200)
    wifi_rssi_min_dbm: int | None = Field(None, ge=-100, le=-30)
    ble_rssi_threshold_dbm: int | None = Field(None, ge=-100, le=-30)

    # Feature flags
    require_wifi: bool = Field(default=True, description="If true, reject without Wi-Fi signal")
    require_ble: bool = Field(default=False, description="If true, reject without BLE signal")
    require_gps: bool = Field(default=True, description="If true, reject without GPS signal")

    # Calibration
    calibration_mode: bool = Field(default=False, description="If true, bypass all thresholds")

    created_at: datetime | None = None
    updated_at: datetime | None = None
    updated_by: str | None = Field(None, description="Admin who last updated this config")
