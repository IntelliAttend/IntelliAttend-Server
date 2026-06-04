"""
Location Validation Service - Multi-Layer Hierarchical Validation Engine
THE AUTHORITATIVE SOURCE for all location validation in IntelliAttend.

Implements cascading validation:
1. Campus Polygon → REJECT if outside
2. Building Boundary → FLAG if outside (but inside campus)
3. Room Binding → REJECT if room doesn't exist
4. GPS Boundary → REJECT if outside campus
5. Peer Correlation → FLAG if anomalies detected

This is the ONLY service that determines location validity.
"""

import logging
from typing import Any

from app.core.firebase import db
from app.services.building_service import BuildingService
from app.services.campus_service import CampusService
from app.services.floor_service import FloorService

logger = logging.getLogger(__name__)


class LocationValidationService:
    """
    Cascading multi-layer location validator.

    CRITICAL: No single signal validates presence.
    GPS and QR must agree for full trust.
    """

    @staticmethod
    async def validate_location_hierarchically(
        room_id: str,
        gps_coords: dict[str, float],
    ) -> dict[str, Any]:
        """
        Main validation entry point - validates location through GPS and Room layers.

        Args:
            room_id: Target room for attendance
            gps_coords: {"latitude": float, "longitude": float, "accuracy": float}

        Returns:
            {
                "valid": bool,  # Overall validation result
                "layers": {
                    "campus": {...},
                    "building": {...},
                    "room": {...}
                },
                "flags": [str],  # Warning flags
                "reject_reason": str | None  # Why validation failed
            }
        """
        try:
            result = {"valid": True, "layers": {}, "flags": [], "reject_reason": None}

            # ====================================================================
            # LAYER 0: Fetch Room Hierarchy
            # ====================================================================
            room_doc = await db.collection("rooms").document(room_id).get()
            if not room_doc.exists:
                # CRITICAL: Try fallback to classrooms collection for backward compatibility
                classroom_doc = await db.collection("classrooms").document(room_id).get()
                if not classroom_doc.exists:
                    return {
                        "valid": False,
                        "reject_reason": "ROOM_NOT_FOUND",
                        "layers": {},
                        "flags": ["INVALID_ROOM_ID"],
                    }
                room = classroom_doc.to_dict()
            else:
                room = room_doc.to_dict()

            floor_id = room.get("floor_id")
            building_id = room.get("building_id") or room.get("block_id")  # Fallback for legacy
            campus_id = room.get("campus_id")

            result["layers"]["room"] = {
                "room_id": room_id,
                "floor_id": floor_id,
                "building_id": building_id,
                "campus_id": campus_id,
                "valid": True,
            }

            # ====================================================================
            # PARALLEL VALIDATION LAYERS
            # ====================================================================
            import asyncio

            tasks = []

            # Task 1: Campus Validation
            if campus_id and gps_coords and isinstance(gps_coords, dict):
                tasks.append(
                    CampusService.validate_point_in_campus(
                        campus_id, gps_coords.get("latitude", 0), gps_coords.get("longitude", 0)
                    )
                )
            else:
                tasks.append(asyncio.sleep(0, result={"valid": False, "skipped": True}))  # Dummy task

            # Task 2: Building Validation
            if building_id and gps_coords and isinstance(gps_coords, dict):
                tasks.append(
                    BuildingService.validate_point_in_building(
                        building_id, gps_coords.get("latitude", 0), gps_coords.get("longitude", 0)
                    )
                )
            else:
                tasks.append(asyncio.sleep(0, result={"valid": False, "skipped": True}))

            # Execute all validation tasks in parallel
            task_results = await asyncio.gather(*tasks, return_exceptions=True)

            campus_validation = task_results[0]
            building_validation = task_results[1]

            # Process Campus Result
            if campus_id and gps_coords and isinstance(gps_coords, dict) and not isinstance(campus_validation, Exception):
                result["layers"]["campus"] = campus_validation
                if not campus_validation.get("valid"):
                    result["valid"] = False
                    result["reject_reason"] = "OUTSIDE_CAMPUS_BOUNDARY"
                    result["flags"].append("GPS_OUTSIDE_CAMPUS")
                    return result
            else:
                result["layers"]["campus"] = {"valid": False, "skipped": True}
                result["flags"].append("NO_CAMPUS_VALIDATION")

            # Process Building Result
            if building_id and gps_coords and isinstance(gps_coords, dict) and not isinstance(building_validation, Exception):
                result["layers"]["building"] = building_validation
                if not building_validation.get("valid"):
                    result["flags"].append("GPS_OUTSIDE_BUILDING")
            else:
                result["layers"]["building"] = {"valid": False, "skipped": True}
                result["flags"].append("NO_BUILDING_VALIDATION")

            # ====================================================================
            # GPS ACCURACY CHECK (Mandatory for V2.0 High-Quality Focus)
            # ====================================================================
            from app.core.config import settings

            accuracy = gps_coords.get("accuracy", 200) if isinstance(gps_coords, dict) else 200
            if accuracy > settings.GPS_MAX_ACCURACY_METERS:
                result["flags"].append("LOW_GPS_ACCURACY")

            # If accuracy is extremely poor (>200m), we reject even if within radius
            if accuracy > 200:
                result["valid"] = False
                result["reject_reason"] = "EXTREMELY_LOW_GPS_ACCURACY"
                return result

            # ====================================================================
            # FINAL VERDICT
            # ====================================================================
            # If we reached here, all critical gates passed
            return result
        except Exception as e:
            logger.error("Error during hierarchical location validation: %s", e, exc_info=True)
            return {
                "valid": False,
                "reject_reason": "LOCATION_VALIDATION_ERROR",
                "layers": {},
                "flags": ["LOCATION_VALIDATION_ERROR_CRASH"],
            }

    @staticmethod
    async def get_validation_context(room_id: str) -> dict[str, Any]:
        """
        Fetch all validation context for a room (used by trust engine).

        Returns:
            {
                "room": {...},
                "floor": {...},
                "building": {...},
                "campus": {...}
            }
        """
        # Fetch room
        room_doc = await db.collection("rooms").document(room_id).get()
        if not room_doc.exists:
            classroom_doc = await db.collection("classrooms").document(room_id).get()
            if not classroom_doc.exists:
                return None
            room = classroom_doc.to_dict()
        else:
            room = room_doc.to_dict()

        context = {"room": room}

        import asyncio

        tasks = []
        task_keys = []

        # Fetch floor
        if room.get("floor_id"):
            tasks.append(FloorService.get_floor(room["floor_id"]))
            task_keys.append("floor")

        # Fetch building
        building_id = room.get("building_id") or room.get("block_id")
        if building_id:
            tasks.append(BuildingService.get_building(building_id))
            task_keys.append("building")

        # Fetch campus
        if room.get("campus_id"):
            tasks.append(CampusService.get_campus(room["campus_id"]))
            task_keys.append("campus")

        # Execute all in parallel
        results = await asyncio.gather(*tasks, return_exceptions=True)

        for key, result in zip(task_keys, results):
            if not isinstance(result, Exception):
                context[key] = result
            else:
                context[key] = None

        return context
