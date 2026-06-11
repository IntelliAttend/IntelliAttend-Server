"""
Floor Service - Floor Management within Building Hierarchy
Handles Floor CRUD operations
"""

from typing import Any

from google.cloud import firestore
from google.cloud.firestore import SERVER_TIMESTAMP, FieldFilter

from app.core.firebase import db
from app.schemas.campus_schema import AuditAction, FloorCreate, FloorUpdate
from app.services.infra.building_service import BuildingService


class FloorService:
    """Floor management with building hierarchy validation"""

    COLLECTION = "floors"

    # ========================================================================
    # CRUD OPERATIONS
    # ========================================================================

    @staticmethod
    async def create_floor(floor: FloorCreate, created_by: str = "system") -> str:
        """
        Register a new floor within a building.
        """
        # Validate parent building exists
        building = await BuildingService.get_building(floor.building_id)
        if not building:
            raise ValueError(f"Building {floor.building_id} not found")

        floor_dict = floor.model_dump()
        floor_dict["campus_id"] = building.get("campus_id")  # Inherit from building
        floor_dict["created_at"] = SERVER_TIMESTAMP
        floor_dict["updated_at"] = SERVER_TIMESTAMP
        floor_id = floor.floor_id

        await db.collection(FloorService.COLLECTION).document(floor_id).set(floor_dict)

        # Log creation
        await FloorService._log_audit(
            entity_id=floor_id, action=AuditAction.CREATE, user_id=created_by, new_value=floor_dict
        )

        return floor_id

    @staticmethod
    async def get_floor(floor_id: str) -> dict[str, Any] | None:
        """Fetch floor details by ID"""
        doc = await db.collection(FloorService.COLLECTION).document(floor_id).get()
        if doc.exists:
            data = doc.to_dict()
            # Count rooms on this floor
            rooms = (
                db.collection("rooms")
                .where(filter=FieldFilter("floor_id", "==", floor_id))
                .stream()
            )
            count = 0
            async for _ in rooms:
                count += 1
            data["room_count"] = count
            return data
        return None

    @staticmethod
    async def list_floors(
        building_id: str | None = None, status: str | None = None
    ) -> list[dict[str, Any]]:
        """List floors, optionally filtered by building and/or status"""
        query = db.collection(FloorService.COLLECTION)

        if building_id:
            query = query.where(filter=FieldFilter("building_id", "==", building_id))
        if status:
            query = query.where(filter=FieldFilter("status", "==", status))

        docs = query.stream()
        floors = []
        async for doc in docs:
            data = doc.to_dict()
            # Add room count
            rooms = (
                db.collection("rooms").where(filter=FieldFilter("floor_id", "==", doc.id)).stream()
            )
            count = 0
            async for _ in rooms:
                count += 1
            data["room_count"] = count
            floors.append(data)

        return floors

    @staticmethod
    async def update_floor(floor_id: str, updates: FloorUpdate, updated_by: str = "system") -> bool:
        """Update floor with audit trail"""
        current = await FloorService.get_floor(floor_id)
        if not current:
            return False

        update_dict = {k: v for k, v in updates.model_dump().items() if v is not None}
        update_dict["updated_at"] = SERVER_TIMESTAMP

        await db.collection(FloorService.COLLECTION).document(floor_id).update(update_dict)

        # Log changes
        for field, new_value in update_dict.items():
            if field != "updated_at" and field in current:
                await FloorService._log_audit(
                    entity_id=floor_id,
                    action=AuditAction.UPDATE,
                    user_id=updated_by,
                    field_changed=field,
                    previous_value={field: current[field]},
                    new_value={field: new_value},
                )

        return True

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
        """Write audit log entry for floor changes"""
        audit_entry = {
            "entity_type": "floor",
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
    async def get_audit_trail(floor_id: str) -> list[dict[str, Any]]:
        """Retrieve audit history for a floor"""
        docs = (
            db.collection("audit_logs")
            .where(filter=FieldFilter("entity_type", "==", "floor"))
            .where(filter=FieldFilter("entity_id", "==", floor_id))
            .order_by("timestamp", direction=firestore.Query.DESCENDING)
            .stream()
        )

        results = []
        async for doc in docs:
            results.append(doc.to_dict())
        return results
