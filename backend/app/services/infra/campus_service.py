"""
Campus Service - Geospatial Operations for Campus Entities
Handles Campus CRUD, polygon validation, and point-in-polygon checks
"""

from typing import Any


from app.schemas.campus_schema import AuditAction, CampusCreate, CampusUpdate


class CampusService:
    """
    Campus management service with geofencing capabilities.
    Implements ray-casting algorithm for point-in-polygon validation.
    """

    COLLECTION = "campuses"

    # ========================================================================
    # CRUD OPERATIONS
    # ========================================================================

    @staticmethod
    async def create_campus(campus: CampusCreate, created_by: str = "system") -> str:
        """
        Register a new campus with polygon boundaries.
        """
        raise NotImplementedError("PostgreSQL migration pending")

    @staticmethod
    async def get_campus(campus_id: str, include_counts: bool = False) -> dict[str, Any] | None:
        """Fetch campus details by ID"""
        raise NotImplementedError("PostgreSQL migration pending")

    @staticmethod
    async def list_campuses(status: str | None = None) -> list[dict[str, Any]]:
        """List all campuses, optionally filtered by status"""
        raise NotImplementedError("PostgreSQL migration pending")

    @staticmethod
    async def update_campus(
        campus_id: str, updates: CampusUpdate, updated_by: str = "system"
    ) -> bool:
        """
        Update campus with audit trail.
        """
        raise NotImplementedError("PostgreSQL migration pending")

    @staticmethod
    async def deactivate_campus(campus_id: str, user_id: str = "system") -> bool:
        """Deactivate a campus (soft delete)"""
        success = await CampusService.update_campus(
            campus_id, CampusUpdate(status="INACTIVE"), updated_by=user_id
        )

        if success:
            await CampusService._log_audit(
                entity_id=campus_id, action=AuditAction.DEACTIVATE, user_id=user_id
            )

        return success

    # ========================================================================
    # GEOSPATIAL VALIDATION
    # ========================================================================

    @staticmethod
    def point_in_polygon(point: tuple[float, float], polygon: list[tuple[float, float]]) -> bool:
        """
        Ray-casting algorithm to determine if point is inside polygon.
        """
        x, y = point
        n = len(polygon)
        inside = False

        if n == 0:
            return False

        p1x, p1y = polygon[0]
        for i in range(n + 1):
            p2x, p2y = polygon[i % n]
            if y > min(p1y, p2y):
                if y <= max(p1y, p2y):
                    if x <= max(p1x, p2x):
                        if p1y != p2y:
                            xinters = (y - p1y) * (p2x - p1x) / (p2y - p1y) + p1x
                            if p1x == p2x or x <= xinters:
                                inside = not inside
            p1x, p1y = p2x, p2y

        return inside

    @staticmethod
    async def validate_point_in_campus(
        campus_id: str, latitude: float, longitude: float
    ) -> dict[str, Any]:
        """
        First gate in location validation: Check if GPS coordinates are within campus boundary.
        """
        campus = await CampusService.get_campus(campus_id)
        if not campus:
            return {"valid": False, "error": "Campus not found"}

        # Extract polygon coordinates
        boundary = campus.get("boundary_polygon", {}).get("coordinates", [])
        polygon_points = [(coord["latitude"], coord["longitude"]) for coord in boundary]

        # Check point-in-polygon
        inside_polygon = CampusService.point_in_polygon((latitude, longitude), polygon_points)

        # Calculate distance from center
        center = campus.get("center_coordinates", {})
        distance = CampusService._haversine_distance(
            latitude, longitude, center.get("latitude", 0), center.get("longitude", 0)
        )

        # Fallback to radius check if polygon check fails but radius is defined
        inside_radius = False
        if not inside_polygon and campus.get("radius_meters"):
            inside_radius = distance <= campus["radius_meters"]

        return {
            "valid": inside_polygon or inside_radius,
            "inside_polygon": inside_polygon,
            "inside_radius": inside_radius,
            "distance_from_center": round(distance, 2),
            "campus_name": campus.get("name", "Unknown"),
            "campus_id": campus_id,
        }

    @staticmethod
    def _haversine_distance(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
        """Calculate distance between two GPS points in meters"""
        import math

        R = 6371000  # Earth radius in meters
        phi1, phi2 = math.radians(lat1), math.radians(lat2)
        dphi = math.radians(lat2 - lat1)
        dlambda = math.radians(lon2 - lon1)
        a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
        return 2 * R * math.asin(math.sqrt(a))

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
        reason: str | None = None,
    ):
        """Write immutable audit log entry"""
        raise NotImplementedError("PostgreSQL migration pending")

    @staticmethod
    async def get_audit_trail(campus_id: str) -> list[dict[str, Any]]:
        """Retrieve audit history for a campus"""
        raise NotImplementedError("PostgreSQL migration pending")
