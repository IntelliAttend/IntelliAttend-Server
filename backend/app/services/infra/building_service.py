"""
Building Service - Building Management within Campus Hierarchy
Handles Building CRUD operations and geospatial validation
"""

from typing import Any

from google.cloud import firestore
from google.cloud.firestore import SERVER_TIMESTAMP, FieldFilter

from app.core.firebase import db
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
        # Validate parent campus exists
        campus = await CampusService.get_campus(building.campus_id)
        if not campus:
            raise ValueError(f"Campus {building.campus_id} not found")

        building_dict = building.model_dump()
        building_dict["created_at"] = SERVER_TIMESTAMP
        building_dict["updated_at"] = SERVER_TIMESTAMP
        building_id = building.building_id

        # Convert Pydantic models to dicts
        if hasattr(building.center_coordinates, "model_dump"):
            building_dict["center_coordinates"] = building.center_coordinates.model_dump()

        if building.boundary_polygon and hasattr(building.boundary_polygon, "coordinates"):
            building_dict["boundary_polygon"] = {
                "coordinates": [
                    coord.model_dump() for coord in building.boundary_polygon.coordinates
                ]
            }

        await db.collection(BuildingService.COLLECTION).document(building_id).set(building_dict)

        # Log creation
        await BuildingService._log_audit(
            entity_id=building_id,
            action=AuditAction.CREATE,
            user_id=created_by,
            new_value=building_dict,
        )

        return building_id

    @staticmethod
    async def get_building(building_id: str, include_counts: bool = False) -> dict[str, Any] | None:
        """Fetch building details by ID"""
        doc = await db.collection(BuildingService.COLLECTION).document(building_id).get()
        if doc.exists:
            data = doc.to_dict()
            if include_counts:
                # Count floors and rooms
                floors = (
                    db.collection("floors")
                    .where(filter=FieldFilter("building_id", "==", building_id))
                    .stream()
                )
                f_count = 0
                async for _ in floors:
                    f_count += 1
                data["floor_count"] = f_count

                rooms = (
                    db.collection("rooms")
                    .where(filter=FieldFilter("building_id", "==", building_id))
                    .stream()
                )
                r_count = 0
                async for _ in rooms:
                    r_count += 1
                data["room_count"] = r_count

            return data
        return None

    @staticmethod
    async def list_buildings(
        campus_id: str | None = None, status: str | None = None
    ) -> list[dict[str, Any]]:
        """List buildings, optionally filtered by campus and/or status"""
        query = db.collection(BuildingService.COLLECTION)

        if campus_id:
            query = query.where(filter=FieldFilter("campus_id", "==", campus_id))
        if status:
            query = query.where(filter=FieldFilter("status", "==", status))

        docs = query.stream()
        buildings = []
        async for doc in docs:
            data = doc.to_dict()
            # Add counts
            floors = (
                db.collection("floors")
                .where(filter=FieldFilter("building_id", "==", doc.id))
                .stream()
            )
            f_count = 0
            async for _ in floors:
                f_count += 1
            data["floor_count"] = f_count

            rooms = (
                db.collection("rooms")
                .where(filter=FieldFilter("building_id", "==", doc.id))
                .stream()
            )
            r_count = 0
            async for _ in rooms:
                r_count += 1
            data["room_count"] = r_count

            buildings.append(data)

        return buildings

    @staticmethod
    async def update_building(
        building_id: str, updates: BuildingUpdate, updated_by: str = "system"
    ) -> bool:
        """Update building with audit trail"""
        current = await BuildingService.get_building(building_id)
        if not current:
            return False

        update_dict = {k: v for k, v in updates.model_dump().items() if v is not None}

        # Convert Pydantic models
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

        await db.collection(BuildingService.COLLECTION).document(building_id).update(update_dict)

        # Log changes
        for field, new_value in update_dict.items():
            if field != "updated_at" and field in current:
                await BuildingService._log_audit(
                    entity_id=building_id,
                    action=AuditAction.UPDATE,
                    user_id=updated_by,
                    field_changed=field,
                    previous_value={field: current[field]},
                    new_value={field: new_value},
                )

        return True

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
        audit_entry = {
            "entity_type": "building",
            "entity_id": entity_id,
            "action": action.value,
            "user_id": user_id,
            "timestamp": SERVER_TIMESTAMP,
            "field_changed": field_changed,
            "previous_value": previous_value,
            "new_value": new_value,
        }
        await db.collection("audit_logs").add(audit_entry)

    @staticmethod
    async def get_audit_trail(building_id: str) -> list[dict[str, Any]]:
        """Retrieve audit history for a building"""
        docs = (
            db.collection("audit_logs")
            .where(filter=FieldFilter("entity_type", "==", "building"))
            .where(filter=FieldFilter("entity_id", "==", building_id))
            .order_by("timestamp", direction=firestore.Query.DESCENDING)
            .stream()
        )

        results = []
        async for doc in docs:
            results.append(doc.to_dict())
        return results
