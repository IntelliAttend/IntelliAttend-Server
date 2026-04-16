"""
Campus Service - Geospatial Operations for Campus Entities
Handles Campus CRUD, polygon validation, and point-in-polygon checks
"""

from typing import Any

from google.cloud import firestore
from google.cloud.firestore import SERVER_TIMESTAMP, FieldFilter

from app.core.firebase import db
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
        campus_dict = campus.model_dump()
        campus_dict["created_at"] = SERVER_TIMESTAMP
        campus_dict["updated_at"] = SERVER_TIMESTAMP
        campus_id = campus.campus_id

        # Convert Pydantic models to dicts for Firestore
        if not isinstance(campus_dict.get("center_coordinates"), dict):
            campus_dict["center_coordinates"] = campus.center_coordinates.model_dump()

        if not isinstance(campus_dict.get("boundary_polygon"), dict):
            campus_dict["boundary_polygon"] = {
                "coordinates": [coord.model_dump() for coord in campus.boundary_polygon.coordinates]
            }

        await db.collection(CampusService.COLLECTION).document(campus_id).set(campus_dict)

        # Log creation
        await CampusService._log_audit(
            entity_id=campus_id,
            action=AuditAction.CREATE,
            user_id=created_by,
            new_value=campus_dict,
        )

        return campus_id

    @staticmethod
    async def get_campus(campus_id: str, include_counts: bool = False) -> dict[str, Any] | None:
        """Fetch campus details by ID"""
        doc = await db.collection(CampusService.COLLECTION).document(campus_id).get()
        if doc.exists:
            data = doc.to_dict()
            if include_counts:
                # Count buildings
                buildings = (
                    db.collection("buildings")
                    .where(filter=FieldFilter("campus_id", "==", campus_id))
                    .stream()
                )
                count = 0
                async for _ in buildings:
                    count += 1
                data["building_count"] = count
            return data
        return None

    @staticmethod
    async def list_campuses(status: str | None = None) -> list[dict[str, Any]]:
        """List all campuses, optionally filtered by status"""
        query = db.collection(CampusService.COLLECTION)

        if status:
            query = query.where(filter=FieldFilter("status", "==", status))

        docs = query.stream()
        campuses = []
        async for doc in docs:
            data = doc.to_dict()
            # Add building count
            buildings = (
                db.collection("buildings")
                .where(filter=FieldFilter("campus_id", "==", doc.id))
                .stream()
            )
            count = 0
            async for _ in buildings:
                count += 1
            data["building_count"] = count
            campuses.append(data)

        return campuses

    @staticmethod
    async def update_campus(
        campus_id: str, updates: CampusUpdate, updated_by: str = "system"
    ) -> bool:
        """
        Update campus with audit trail.
        """
        # Fetch current state for audit
        current = await CampusService.get_campus(campus_id)
        if not current:
            return False

        # Prepare update dict (exclude None values)
        update_dict = {k: v for k, v in updates.model_dump().items() if v is not None}

        # Convert Pydantic models to dicts
        if "center_coordinates" in update_dict and hasattr(
            update_dict["center_coordinates"], "model_dump"
        ):
            update_dict["center_coordinates"] = update_dict["center_coordinates"].model_dump()

        if "boundary_polygon" in update_dict and hasattr(
            update_dict["boundary_polygon"], "coordinates"
        ):
            update_dict["boundary_polygon"] = {
                "coordinates": [
                    coord.model_dump() for coord in update_dict["boundary_polygon"].coordinates
                ]
            }

        update_dict["updated_at"] = SERVER_TIMESTAMP

        # Apply update
        await db.collection(CampusService.COLLECTION).document(campus_id).update(update_dict)

        # Log each changed field
        for field, new_value in update_dict.items():
            if field != "updated_at" and field in current:
                await CampusService._log_audit(
                    entity_id=campus_id,
                    action=AuditAction.UPDATE,
                    user_id=updated_by,
                    field_changed=field,
                    previous_value={field: current[field]},
                    new_value={field: new_value},
                )

        return True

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
        audit_entry = {
            "entity_type": "campus",
            "entity_id": entity_id,
            "action": action.value,
            "user_id": user_id,
            "timestamp": SERVER_TIMESTAMP,
            "field_changed": field_changed,
            "previous_value": previous_value,
            "new_value": new_value,
            "reason": reason,
        }

        await db.collection("audit_logs").add(audit_entry)

    @staticmethod
    async def get_audit_trail(campus_id: str) -> list[dict[str, Any]]:
        """Retrieve audit history for a campus"""
        docs = (
            db.collection("audit_logs")
            .where(filter=FieldFilter("entity_type", "==", "campus"))
            .where(filter=FieldFilter("entity_id", "==", campus_id))
            .order_by("timestamp", direction=firestore.Query.DESCENDING)
            .stream()
        )

        results = []
        async for doc in docs:
            results.append(doc.to_dict())
        return results
