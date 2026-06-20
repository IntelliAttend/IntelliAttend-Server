"""
Building Service - Building Management within Campus Hierarchy
Handles Building CRUD operations and geospatial validation
"""

from typing import Any


from app.schemas.campus_schema import AuditAction, BuildingCreate, BuildingUpdate
from app.services.infra.campus_service import CampusService


class BuildingService:
    """Building management with campus hierarchy validation"""

    COLLECTION = "buildings"

    # ========================================================================
    # CRUD OPERATIONS
    # ========================================================================

    @staticmethod
    async def create_building(building: BuildingCreate, created_by: str = "system") -> str:
        """
        Register a new building within a campus.
        """
        raise NotImplementedError("PostgreSQL migration pending")

    @staticmethod
    async def get_building(building_id: str, include_counts: bool = False) -> dict[str, Any] | None:
        """Fetch building details by ID"""
        raise NotImplementedError("PostgreSQL migration pending")

    @staticmethod
    async def list_buildings(
        campus_id: str | None = None, status: str | None = None
    ) -> list[dict[str, Any]]:
        """List buildings, optionally filtered by campus and/or status"""
        raise NotImplementedError("PostgreSQL migration pending")

    @staticmethod
    async def update_building(
        building_id: str, updates: BuildingUpdate, updated_by: str = "system"
    ) -> bool:
        """Update building with audit trail"""
        raise NotImplementedError("PostgreSQL migration pending")

    # ========================================================================
    # GEOSPATIAL VALIDATION
    # ========================================================================

    @staticmethod
    async def validate_point_in_building(
        building_id: str, latitude: float, longitude: float
    ) -> dict[str, Any]:
        """
        Second gate in location validation: Check if GPS is within building boundary.
        """
        building = await BuildingService.get_building(building_id)
        if not building:
            return {"valid": False, "error": "Building not found"}

        # Check if building has polygon boundary
        boundary = building.get("boundary_polygon", {}).get("coordinates", [])

        if boundary:
            polygon_points = [(coord["latitude"], coord["longitude"]) for coord in boundary]
            inside_polygon = CampusService.point_in_polygon((latitude, longitude), polygon_points)
        else:
            inside_polygon = False

        # Calculate distance from building center
        center = building.get("center_coordinates", {})
        distance = CampusService._haversine_distance(
            latitude, longitude, center.get("latitude", 0), center.get("longitude", 0)
        )

        # Fallback to radius check
        inside_radius = False
        if not inside_polygon and building.get("radius_meters"):
            inside_radius = distance <= building["radius_meters"]

        return {
            "valid": inside_polygon or inside_radius,
            "inside_polygon": inside_polygon,
            "inside_radius": inside_radius,
            "distance_from_center": round(distance, 2),
            "building_name": building.get("name", "Unknown"),
            "building_id": building_id,
            "campus_id": building.get("campus_id"),
        }

    # ========================================================================
    # AUDIT LOGGING
    # ========================================================================

    @staticmethod
    async def _log_audit(
        entity_id: str,
        action: AuditAction,
        user_id: str,
        field_changed: str | None = None,
        previous_value: dict | None = None,
        new_value: dict | None = None,
    ):
        """Write audit log entry for building changes"""
        raise NotImplementedError("PostgreSQL migration pending")

    @staticmethod
    async def get_audit_trail(building_id: str) -> list[dict[str, Any]]:
        """Retrieve audit history for a building"""
        raise NotImplementedError("PostgreSQL migration pending")
