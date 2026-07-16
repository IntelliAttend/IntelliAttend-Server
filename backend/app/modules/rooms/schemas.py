from pydantic import BaseModel, Field


class GPSUpdateRequest(BaseModel):
    lat: float = Field(..., ge=-90, le=90)
    lng: float = Field(..., ge=-180, le=180)
    radius: int = Field(200, ge=10, le=5000)


class GPSUpdateResponse(BaseModel):
    success: bool = True
    room_id: str
    message: str = "GPS coordinates updated"


class CreateRoomRequest(BaseModel):
    room_number: str = Field(..., min_length=1, max_length=20)
    building: str = Field(..., min_length=1, max_length=50)
    floor: str | None = Field(None, max_length=20)
    department_id: str | None = None
    campus_id: str | None = Field(None, max_length=50)
    latitude: float | None = Field(None, ge=-90, le=90)
    longitude: float | None = Field(None, ge=-180, le=180)
    geofence_radius: int = Field(200, ge=10, le=5000)


class UpdateRoomRequest(BaseModel):
    room_number: str | None = Field(None, min_length=1, max_length=20)
    building: str | None = Field(None, min_length=1, max_length=50)
    floor: str | None = Field(None, max_length=20)
    department_id: str | None = None
    campus_id: str | None = Field(None, max_length=50)
    latitude: float | None = Field(None, ge=-90, le=90)
    longitude: float | None = Field(None, ge=-180, le=180)
    geofence_radius: int | None = Field(None, ge=10, le=5000)
    status: str | None = Field(None, pattern="^(active|archived)$")


class RoomDetailResponse(BaseModel):
    id: str
    room_number: str
    building: str
    floor: str | None = None
    department_id: str | None = None
    campus_id: str | None = None
    status: str
    latitude: float | None = None
    longitude: float | None = None
    geofence_radius: int = 200
    board_count: int = 0
    active_sessions: int = 0
    created_at: str | None = None
    updated_at: str | None = None
