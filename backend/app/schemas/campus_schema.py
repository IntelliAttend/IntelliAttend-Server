"""
Campus Geospatial Schemas - Spatial Hierarchy Models
Enterprise-grade schemas for Campus → Building → Floor hierarchy with polygon boundaries
"""

from datetime import datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field, ConfigDict, field_validator


class Coordinate(BaseModel):
    """Basic latitude/longitude coordinate pair"""

    latitude: float = Field(..., ge=-90, le=90, description="Latitude in decimal degrees")
    longitude: float = Field(..., ge=-180, le=180, description="Longitude in decimal degrees")

    model_config = {"from_attributes": True}


class BoundaryPolygon(BaseModel):
    """
    Closed polygon boundary defined by ordered list of coordinates.
    First and last points should be identical to close the polygon.
    """

    coordinates: list[Coordinate] = Field(
        ..., min_length=4, description="List of coordinates forming closed polygon"
    )

    @field_validator("coordinates")
    @classmethod
    def validate_closed_polygon(cls, v: list[Coordinate]) -> list[Coordinate]:
        """Ensure polygon is closed (first point = last point)"""
        if len(v) < 4:
            raise ValueError("Polygon must have at least 4 points (including closing point)")

        first = v[0]
        last = v[-1]

        # Check if already closed
        if first.latitude != last.latitude or first.longitude != last.longitude:
            # Auto-close by appending first point
            v.append(first)

        return v


class GeoFenceType(str, Enum):
    """Type of geographic boundary"""

    POLYGON = "polygon"
    CIRCLE = "circle"


class CampusBase(BaseModel):
    """Base campus attributes"""

    name: str = Field(..., min_length=3, max_length=200, description="Official campus name")
    address: str | None = Field(None, max_length=500, description="Full postal address")
    city: str | None = Field(None, max_length=100)
    state: str | None = Field(None, max_length=100)
    country: str = Field(default="India", max_length=100)
    pin_code: str | None = Field(None, max_length=20)
    campus_size_acres: float | None = Field(None, ge=0, description="Physical campus size")
    timezone: str = Field(default="Asia/Kolkata", description="IANA timezone identifier")
    status: str = Field(default="ACTIVE", pattern="^(ACTIVE|INACTIVE)$")


class CampusCreate(CampusBase):
    """Schema for creating a new campus"""

    campus_id: str = Field(
        ...,
        min_length=3,
        max_length=50,
        pattern="^[a-z0-9_]+$",
        description="Unique campus identifier (lowercase, underscores allowed)",
    )
    center_coordinates: Coordinate = Field(..., description="Geographic center of campus")
    boundary_polygon: BoundaryPolygon = Field(..., description="Campus boundary as closed polygon")

    # Optional circle fallback for simple campuses
    radius_meters: int | None = Field(
        None, ge=50, le=5000, description="Radius if using circular geofence (fallback)"
    )


class CampusUpdate(BaseModel):
    """Schema for updating campus (all fields optional)"""

    name: str | None = Field(None, min_length=3, max_length=200)
    address: str | None = None
    city: str | None = None
    state: str | None = None
    country: str | None = None
    pin_code: str | None = None
    center_coordinates: Coordinate | None = None
    boundary_polygon: BoundaryPolygon | None = None
    radius_meters: int | None = None
    status: str | None = Field(None, pattern="^(ACTIVE|INACTIVE)$")


class CampusResponse(CampusBase):
    """Campus with metadata for API responses"""

    campus_id: str
    center_coordinates: Coordinate
    boundary_polygon: BoundaryPolygon
    radius_meters: int | None = None
    building_count: int | None = Field(0, description="Number of buildings in campus")
    created_at: datetime | None = None
    updated_at: datetime | None = None


# ============================================================================
# BUILDING SCHEMAS
# ============================================================================


class BuildingBase(BaseModel):
    """Base building attributes"""

    name: str = Field(..., min_length=2, max_length=200, description="Building name or code")
    building_code: str | None = Field(
        None, max_length=50, description="Short code (e.g., 'CI', 'CSE')"
    )
    description: str | None = Field(None, max_length=500)
    status: str = Field(default="ACTIVE", pattern="^(ACTIVE|INACTIVE|UNDER_CONSTRUCTION)$")


class BuildingCreate(BuildingBase):
    """Schema for creating a new building"""

    building_id: str = Field(
        ...,
        min_length=3,
        max_length=50,
        pattern="^[a-z0-9_]+$",
        description="Unique building identifier",
    )
    campus_id: str = Field(..., description="Parent campus ID")
    center_coordinates: Coordinate = Field(..., description="Building center point")
    boundary_polygon: BoundaryPolygon | None = Field(
        None, description="Building footprint polygon"
    )
    radius_meters: int | None = Field(
        None, ge=10, le=500, description="Radius if using circular boundary"
    )


class BuildingUpdate(BaseModel):
    """Schema for updating building"""

    name: str | None = Field(None, min_length=2, max_length=200)
    building_code: str | None = None
    description: str | None = None
    center_coordinates: Coordinate | None = None
    boundary_polygon: BoundaryPolygon | None = None
    radius_meters: int | None = None
    status: str | None = Field(None, pattern="^(ACTIVE|INACTIVE|UNDER_CONSTRUCTION)$")


class BuildingResponse(BuildingBase):
    """Building with metadata for API responses"""

    building_id: str
    campus_id: str
    center_coordinates: Coordinate
    boundary_polygon: BoundaryPolygon | None = None
    radius_meters: int | None = None
    floor_count: int | None = Field(0, description="Number of floors")
    room_count: int | None = Field(0, description="Total rooms across all floors")
    created_at: datetime | None = None
    updated_at: datetime | None = None


# ============================================================================
# FLOOR SCHEMAS
# ============================================================================


class FloorBase(BaseModel):
    """Base floor attributes"""

    floor_number: int = Field(..., ge=-5, le=100, description="Floor level (0=ground, -1=basement)")
    name: str | None = Field(
        None, max_length=100, description="Floor name (e.g., 'Ground Floor', 'First Floor')"
    )
    description: str | None = Field(None, max_length=500)
    status: str = Field(default="ACTIVE", pattern="^(ACTIVE|INACTIVE)$")


class FloorCreate(FloorBase):
    """Schema for creating a new floor"""

    floor_id: str = Field(
        ...,
        min_length=3,
        max_length=50,
        pattern="^[a-z0-9_]+$",
        description="Unique floor identifier",
    )
    building_id: str = Field(..., description="Parent building ID")


class FloorUpdate(BaseModel):
    """Schema for updating floor"""

    floor_number: int | None = Field(None, ge=-5, le=100)
    name: str | None = None
    description: str | None = None
    status: str | None = Field(None, pattern="^(ACTIVE|INACTIVE)$")


class FloorResponse(FloorBase):
    """Floor with metadata for API responses"""

    floor_id: str
    building_id: str
    campus_id: str | None = Field(None, description="Resolved campus ID from building")
    room_count: int | None = Field(0, description="Number of rooms on this floor")
    created_at: datetime | None = None
    updated_at: datetime | None = None


# ============================================================================
# AUDIT LOG SCHEMA
# ============================================================================


class AuditAction(str, Enum):
    """Types of audit actions"""

    CREATE = "CREATE"
    UPDATE = "UPDATE"
    DELETE = "DELETE"
    ACTIVATE = "ACTIVATE"
    DEACTIVATE = "DEACTIVATE"


class AuditLog(BaseModel):
    """
    Immutable audit log for infrastructure changes.
    Tracks who changed what, when, and provides before/after snapshots.
    """

    audit_id: str | None = Field(None, description="Auto-generated audit ID")
    entity_type: str = Field(
        ..., description="Type of entity (campus, building, floor, wifi, ble, etc.)"
    )
    entity_id: str = Field(..., description="ID of the entity that was changed")
    action: AuditAction = Field(..., description="Type of action performed")

    # Who made the change
    user_id: str = Field(..., description="User ID who made the change")
    user_email: str | None = Field(None, description="User email for human readability")
    user_role: str | None = Field(None, description="User role at time of change")

    # What changed
    field_changed: str | None = Field(None, description="Specific field changed (if UPDATE)")
    previous_value: dict[str, Any] | None = Field(None, description="Value before change")
    new_value: dict[str, Any] | None = Field(None, description="Value after change")

    # When
    timestamp: datetime = Field(
        default_factory=datetime.utcnow, description="UTC timestamp of change"
    )

    # Why (optional)
    reason: str | None = Field(None, max_length=500, description="Reason for change")

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "entity_type": "campus",
                "entity_id": "mrcet_main",
                "action": "UPDATE",
                "user_id": "admin_001",
                "user_email": "admin@mrcet.ac.in",
                "field_changed": "boundary_polygon",
                "previous_value": {"coordinates": []},
                "new_value": {"coordinates": []},
                "reason": "GPS survey correction",
            }
        },
        from_attributes=True,
    )
