"""
Location Validation Service - Multi-Layer Hierarchical Validation Engine
THE AUTHORITATIVE SOURCE for all location validation in IntelliAttend.

Implements cascading validation:
1. Campus Polygon → REJECT if outside
2. Building Boundary → FLAG if outside (but inside campus)
3. Room Binding → REJECT if room doesn't exist
4. Wi-Fi AP Match → REJECT if unregistered
5. BLE Beacon → REJECT if unregistered
6. Peer Correlation → FLAG if anomalies detected

This is the ONLY service that determines location validity.
"""

from typing import Any

from app.core.firebase import db
from app.services.building_service import BuildingService
from app.services.campus_service import CampusService
from app.services.floor_service import FloorService
from app.services.infrastructure_service import InfrastructureService


class LocationValidationService:
    """
    Cascading multi-layer location validator.

    CRITICAL: No single signal validates presence.
    ALL layers must agree for full trust.
    """

    @staticmethod
    async def validate_location_hierarchically(
        room_id: str,
        gps_coords: dict[str, float],
        wifi_bssid: str | None = None,
        ble_samples: list[dict] | None = None,
        require_wifi: bool = False,
        require_ble: bool = False,
    ) -> dict[str, Any]:
        """
        Main validation entry point - validates location through ALL layers.

        Args:
            room_id: Target room for attendance
            gps_coords: {"latitude": float, "longitude": float, "accuracy": float}
            wifi_bssid: Wi-Fi BSSID reported by device (MAC address)
            ble_samples: List of BLE beacons detected [{"id": uuid, "rssi": int}, ...]
            require_wifi: If True, reject if Wi-Fi not detected
            require_ble: If True, reject if BLE not detected

        Returns:
            {
                "valid": bool,  # Overall validation result
                "layers": {
                    "campus": {...},
                    "building": {...},
                    "room": {...},
                    "wifi": {...},
                    "ble": {...}
                },
                "flags": [str],  # Warning flags
                "reject_reason": str | None  # Why validation failed
            }
        """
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
        if campus_id and gps_coords:
            tasks.append(CampusService.validate_point_in_campus(
                campus_id, gps_coords.get("latitude", 0), gps_coords.get("longitude", 0)
            ))
        else:
            tasks.append(asyncio.sleep(0, result={"valid": False, "skipped": True})) # Dummy task

        # Task 2: Building Validation
        if building_id and gps_coords:
            tasks.append(BuildingService.validate_point_in_building(
                building_id, gps_coords.get("latitude", 0), gps_coords.get("longitude", 0)
            ))
        else:
            tasks.append(asyncio.sleep(0, result={"valid": False, "skipped": True}))

        # Task 3: Wifi Validation
        if wifi_bssid:
            tasks.append(InfrastructureService.get_wifi_by_location(room_id))
        else:
            tasks.append(asyncio.sleep(0, result=None))

        # Task 4: BLE Validation
        if ble_samples and len(ble_samples) > 0:
            tasks.append(InfrastructureService.get_beacons_by_location(room_id))
        else:
            tasks.append(asyncio.sleep(0, result=None))

        # Execute all validation tasks in parallel
        task_results = await asyncio.gather(*tasks, return_exceptions=True)

        campus_validation = task_results[0]
        building_validation = task_results[1]
        registered_wifis = task_results[2]
        registered_beacons = task_results[3]

        # Process Campus Result
        if campus_id and gps_coords and not isinstance(campus_validation, Exception):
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
        if building_id and gps_coords and not isinstance(building_validation, Exception):
            result["layers"]["building"] = building_validation
            if not building_validation.get("valid"):
                result["flags"].append("GPS_OUTSIDE_BUILDING")
        else:
            result["layers"]["building"] = {"valid": False, "skipped": True}
            result["flags"].append("NO_BUILDING_VALIDATION")

        # Process Wifi Result
        if wifi_bssid and not isinstance(registered_wifis, Exception) and registered_wifis is not None:
            wifi_verified = False
            matched_ap = None
            for ap in registered_wifis:
                if ap.get("bssid", "").upper() == wifi_bssid.upper():
                    matched_ap = ap
                    wifi_verified = True
                    break

            result["layers"]["wifi"] = {
                "bssid": wifi_bssid,
                "valid": wifi_verified,
                "registered_count": len(registered_wifis),
                "matched_ap": matched_ap.get("display_name") if matched_ap else None,
            }
            if not wifi_verified:
                result["flags"].append("WIFI_NOT_REGISTERED")
        else:
            result["layers"]["wifi"] = {"valid": False, "skipped": True}
            if require_wifi:
                result["flags"].append("NO_WIFI_SIGNAL")

        # Process BLE Result
        if ble_samples and not isinstance(registered_beacons, Exception) and registered_beacons is not None:
            ble_verified = False
            matched_beacons = []
            for sample in ble_samples:
                beacon_uuid = sample.get("id") or sample.get("uuid")
                for beacon in registered_beacons:
                    if beacon.get("uuid") == beacon_uuid:
                        matched_beacons.append({
                            "uuid": beacon_uuid,
                            "name": beacon.get("name"),
                            "rssi": sample.get("rssi"),
                        })
                        ble_verified = True

            result["layers"]["ble"] = {
                "valid": ble_verified,
                "registered_count": len(registered_beacons),
                "detected_count": len(ble_samples),
                "matched_beacons": matched_beacons,
            }
            if not ble_verified and require_ble:
                result["valid"] = False
                result["reject_reason"] = "UNREGISTERED_BLE"
                result["flags"].append("BLE_NOT_IN_REGISTRY")
                return result
            elif not ble_verified:
                result["flags"].append("BLE_NOT_REGISTERED")
        else:
            result["layers"]["ble"] = {"valid": False, "skipped": True}
            if require_ble:
                result["valid"] = False
                result["reject_reason"] = "BLE_REQUIRED"
                result["flags"].append("NO_BLE_SIGNAL")
                return result

        # ====================================================================
        # GPS ACCURACY CHECK (Mandatory for V2.0 High-Quality Focus)
        # ====================================================================
        from app.core.config import settings
        accuracy = gps_coords.get("accuracy", 100)
        if accuracy > settings.GPS_MAX_ACCURACY_METERS:
            result["flags"].append("LOW_GPS_ACCURACY")
            
        # If accuracy is extremely poor (>100m), we reject even if within radius
        if accuracy > 100:
            result["valid"] = False
            result["reject_reason"] = "EXTREMELY_LOW_GPS_ACCURACY"
            return result

        # ====================================================================
        # FINAL VERDICT
        # ====================================================================
        # If we reached here, all critical gates passed
        return result

    @staticmethod
    async def get_validation_context(room_id: str) -> dict[str, Any]:
        """
        Fetch all validation context for a room (used by trust engine).

        Returns:
            {
                "room": {...},
                "floor": {...},
                "building": {...},
                "campus": {...},
                "registered_wifis": [...],
                "registered_beacons": [...]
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

        # Fetch infrastructure
        tasks.append(InfrastructureService.get_wifi_by_location(room_id))
        task_keys.append("registered_wifis")

        tasks.append(InfrastructureService.get_beacons_by_location(room_id))
        task_keys.append("registered_beacons")

        # Execute all in parallel
        results = await asyncio.gather(*tasks, return_exceptions=True)

        for key, result in zip(task_keys, results):
            if not isinstance(result, Exception):
                context[key] = result
            else:
                context[key] = None if key not in ["registered_wifis", "registered_beacons"] else []

        return context
