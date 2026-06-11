from pydantic import BaseModel, Field


class GPSUpdateRequest(BaseModel):
    lat: float = Field(..., ge=-90, le=90)
    lng: float = Field(..., ge=-180, le=180)
    radius: int = Field(200, ge=10, le=5000)


class GPSUpdateResponse(BaseModel):
    success: bool = True
    room_id: str
    message: str = "GPS coordinates updated"
