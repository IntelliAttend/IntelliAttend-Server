"""
Trust Engine - Refactored with Single Responsibility Principle
ENHANCED: Methods broken down for testability and maintainability
"""

import hashlib
import logging
import math
from typing import Any

from opentelemetry import trace
from app.core.config import settings
from app.services.location_validation_service import LocationValidationService

logger = logging.getLogger(__name__)
tracer = trace.get_tracer(__name__)


class TrustEngine:
    """
    Computes trust score based on multiple weak signals.
    """
    # High-Quality GPS + Dynamic QR Focus (100 pts total)
    POINTS_QR = 50
    POINTS_GPS = 50
    POINTS_WIFI = 0
    POINTS_BLE = 0

    @staticmethod
    def _hash_signal(value: str) -> str:
        """Hash a hardware signal using system salt (Matches DB Hardening)"""
        salt = getattr(settings, "DEVICE_FINGERPRINT_SALT", "default_salt")
        return hashlib.sha256(f"{value}:{salt}".encode()).hexdigest()

    @staticmethod
    def calculate_distance(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
        """Haversine distance in meters"""
        R = 6371000
        phi1, phi2 = math.radians(lat1), math.radians(lat2)
        dphi = math.radians(lat2 - lat1)
        dlambda = math.radians(lon2 - lon1)
        a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
        return 2 * R * math.asin(math.sqrt(a))

    @classmethod
    async def evaluate_trust(
        cls, 
        qr_valid: bool, 
        proximity_data: dict[str, Any], 
        expected_context: dict[str, Any],
        integrity_verdict: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """
        Main orchestrator for trust scoring (REFACTORED - thin orchestrator)
        Delegates to focused evaluation methods
        """
        total_score = 0
        breakdown = {}
        flags = []
        calibration_mode = expected_context.get("calibration_mode", False)

        # Hierarchical location validation
        with tracer.start_as_current_span("location_validation_hierarchical"):
            location_validation = await cls._perform_location_validation(
                proximity_data, expected_context
            )

        if location_validation:
            flags.extend(location_validation.get("flags", []))
            breakdown["location_validation"] = location_validation

        # Evaluate individual signals
        with tracer.start_as_current_span("evaluate_qr"):
            qr_score = cls._evaluate_qr(qr_valid)
            
        with tracer.start_as_current_span("evaluate_gps"):
            gps_result = await cls._evaluate_gps(proximity_data, expected_context, location_validation)
            
        with tracer.start_as_current_span("evaluate_wifi"):
            wifi_result = await cls._evaluate_wifi(
                proximity_data, expected_context, location_validation
            )
            
        with tracer.start_as_current_span("evaluate_ble"):
            ble_result = await cls._evaluate_bluetooth(
                proximity_data, expected_context, location_validation
            )

        # Integrity Validation (Layer 2)
        integrity_result = cls._evaluate_integrity(integrity_verdict)
        if integrity_result.get("flags"):
            flags.extend(integrity_result["flags"])

        # Aggregate scores
        total_score += qr_score
        total_score += gps_result["score"]
        total_score += wifi_result["score"]
        total_score += ble_result["score"]

        # Determine final status
        status = cls._determine_status(total_score, calibration_mode, location_validation, integrity_verdict)

        if calibration_mode:
            flags.append("CALIBRATION_MODE")

        return {
            "score": total_score,
            "status": status,
            "trust_qr_score": qr_score,
            **gps_result.get("breakdown", {}),
            **wifi_result.get("breakdown", {}),
            **ble_result.get("breakdown", {}),
            "flags": flags,
            "calibration_active": calibration_mode,
            "location_validation_valid": location_validation.get("valid", False) if location_validation else None,
            "integrity_valid": integrity_verdict.get("valid") if integrity_verdict else None
        }

    @staticmethod
    async def _perform_location_validation(
        proximity_data: dict[str, Any], expected_context: dict[str, Any]
    ) -> dict[str, Any] | None:
        """
        Perform hierarchical location validation if room_id available

        Returns:
            Validation result or None
        """
        room_id = expected_context.get("room_id")
        if not room_id:
            return None

        calibration_mode = expected_context.get("calibration_mode", False)
        gps_data = proximity_data.get("gps", {})
        wifi_data = proximity_data.get("wifi", {})
        ble_samples = proximity_data.get("ble", [])

        try:
            return await LocationValidationService.validate_location_hierarchically(
                room_id=room_id,
                gps_coords=(
                    {
                        "latitude": gps_data.get("latitude"),
                        "longitude": gps_data.get("longitude"),
                        "accuracy": gps_data.get("accuracy"),
                    }
                    if gps_data
                    else {}
                ),
                wifi_bssid=wifi_data.get("bssid"),
                ble_samples=ble_samples,
                require_wifi=not calibration_mode,
                require_ble=False,
            )
        except Exception as e:
            logger.error("Location validation failed: %s", e)
            return None

    @staticmethod
    def _evaluate_qr(qr_valid: bool) -> int:
        """
        Evaluate QR token signal

        Args:
            qr_valid: QR token validation result

        Returns:
            Points earned (0 or POINTS_QR)
        """
        return TrustEngine.POINTS_QR if qr_valid else 0

    @classmethod
    async def _evaluate_gps(
        cls,
        proximity_data: dict[str, Any],
        expected_context: dict[str, Any],
        location_validation: dict[str, Any] | None,
    ) -> dict[str, Any]:
        """
        Evaluate GPS signal

        Returns:
            {"score": int, "breakdown": dict, "flags": list}
        """
        gps_data = proximity_data.get("gps")
        if not gps_data:
            return {"score": 0, "breakdown": {"trust_gps_score": 0}, "flags": []}

        flags = []
        breakdown = {}

        # Use hierarchical validation if available
        if location_validation:
            campus_layer = location_validation.get("layers", {}).get("campus", {})
            campus_valid = campus_layer.get("valid", False)

            if campus_valid:
                score = cls.POINTS_GPS
                breakdown["trust_gps_distance"] = campus_layer.get("distance_from_center", 0)
            else:
                score = 0
                flags.append("GPS_OUTSIDE_CAMPUS")

            # Check accuracy
            if gps_data.get("accuracy", 0) > settings.GPS_MAX_ACCURACY_METERS:
                flags.append("LOW_GPS_ACCURACY")

        # Fallback to simple distance check
        elif expected_context.get("latitude"):
            dist = cls.calculate_distance(
                gps_data["latitude"],
                gps_data["longitude"],
                expected_context["latitude"],
                expected_context["longitude"],
            )
            breakdown["trust_gps_distance"] = round(dist, 2)

            if dist <= settings.GPS_GEOFENCE_RADIUS_METERS:
                score = cls.POINTS_GPS
                if gps_data.get("accuracy", 0) > settings.GPS_MAX_ACCURACY_METERS:
                    flags.append("LOW_GPS_ACCURACY")
            else:
                score = 0
        else:
            score = 0

        breakdown["trust_gps_score"] = score
        return {"score": score, "breakdown": breakdown, "flags": flags}

    @classmethod
    async def _evaluate_wifi(
        cls,
        proximity_data: dict[str, Any],
        expected_context: dict[str, Any],
        location_validation: dict[str, Any] | None,
    ) -> dict[str, Any]:
        """
        Evaluate Wi-Fi signal

        Returns:
            {"score": int, "breakdown": dict, "flags": list}
        """
        wifi_data = proximity_data.get("wifi")
        if not wifi_data:
            return {"score": 0, "breakdown": {"trust_wifi_score": 0}, "flags": []}

        flags = []
        breakdown = {}

        # Use hierarchical validation result
        if location_validation:
            wifi_layer = location_validation.get("layers", {}).get("wifi", {})
            if wifi_layer.get("valid"):
                score = cls.POINTS_WIFI
                breakdown["trust_wifi_bssid"] = wifi_data.get("bssid")
            else:
                score = 0

        # Fallback to registry check
        elif expected_context.get("registered_wifis"):
            registered_wifis = expected_context["registered_wifis"]
            provided_bssid = wifi_data.get("bssid", "").upper()
            hashed_bssid = cls._hash_signal(provided_bssid)

            wifi_verified = False
            for reg_wifi in registered_wifis:
                # Compare hashed signals
                if reg_wifi.get("bssid_hash") == hashed_bssid or reg_wifi.get("bssid", "").upper() == provided_bssid:
                    rssi_profile = reg_wifi.get("rssi_profile", {})
                    min_rssi = rssi_profile.get("min", settings.WIFI_RSSI_MIN_DBM)

                    if wifi_data.get("rssi", -100) >= min_rssi:
                        wifi_verified = True
                        break
                    else:
                        flags.append("WEAK_WIFI_SIGNAL")

            score = cls.POINTS_WIFI if wifi_verified else 0
            if not wifi_verified and wifi_data.get("bssid"):
                flags.append("UNREGISTERED_WIFI")
        else:
            score = 0

        breakdown["trust_wifi_score"] = score
        return {"score": score, "breakdown": breakdown, "flags": flags}

    @classmethod
    async def _evaluate_bluetooth(
        cls,
        proximity_data: dict[str, Any],
        expected_context: dict[str, Any],
        location_validation: dict[str, Any] | None,
    ) -> dict[str, Any]:
        """
        Evaluate Bluetooth signal

        Returns:
            {"score": int, "breakdown": dict, "flags": list}
        """
        ble_samples = proximity_data.get("ble", [])
        if not ble_samples:
            return {"score": 0, "breakdown": {"trust_ble_score": 0}, "flags": []}

        flags = []
        breakdown = {}

        # Use hierarchical validation result
        if location_validation:
            ble_layer = location_validation.get("layers", {}).get("ble", {})
            if ble_layer.get("valid"):
                score = cls.POINTS_BLE
                matched = ble_layer.get("matched_beacons", [])
                breakdown["trust_ble_beacons_matched"] = len(matched)
            else:
                score = 0

        # Fallback to registry check
        elif expected_context.get("registered_beacons"):
            registered_beacons = expected_context["registered_beacons"]

            ble_verified = False
            for sample in ble_samples:
                sample_id = sample.get("id") or sample.get("uuid")
                hashed_sample_id = cls._hash_signal(sample_id)

                for reg_b in registered_beacons:
                    if reg_b.get("uuid_hash") == hashed_sample_id or reg_b.get("uuid") == sample_id:
                        min_rssi = reg_b.get("rssi_profile", {}).get("min", settings.BLE_RSSI_THRESHOLD)

                        if sample.get("rssi", -100) >= min_rssi:
                            ble_verified = True
                            break
                if ble_verified:
                    break

            score = cls.POINTS_BLE if ble_verified else 0
        else:
            score = 0

        breakdown["trust_ble_score"] = score
        return {"score": score, "breakdown": breakdown, "flags": flags}

    @staticmethod
    def _evaluate_integrity(integrity_verdict: dict[str, Any] | None) -> dict[str, Any]:
        """Check for integrity violations"""
        if not integrity_verdict:
            return {"flags": []}
        
        flags = []
        if not integrity_verdict.get("device_integrity", True):
            flags.append("FAIL_INTEGRITY_CHECK")
        if integrity_verdict.get("is_rooted", False):
            flags.append("DEVICE_ROOTED")
        if not integrity_verdict.get("nonce_match", True):
            flags.append("INTEGRITY_NONCE_MISMATCH")
            
        return {"flags": flags}

    @staticmethod
    def _determine_status(
        total_score: int, 
        calibration_mode: bool, 
        location_validation: dict[str, Any] | None,
        integrity_verdict: dict[str, Any] | None = None
    ) -> str:
        """
        Determine final acceptance status

        Args:
            total_score: Aggregated trust score
            calibration_mode: Whether in calibration mode
            location_validation: Hierarchical validation result
            integrity_verdict: Play Integrity result

        Returns:
            "ACCEPT" or "REJECT"
        """
        if calibration_mode:
            return "ACCEPT"

        # Critical: Play Integrity failure can override score based on should_block
        if integrity_verdict and integrity_verdict.get("should_block"):
            logger.warning("Rejecting due to Play Integrity failure: %s", integrity_verdict.get("reason"))
            return "REJECT"

        # Critical: Hierarchical validation failure overrides score
        if location_validation and not location_validation.get("valid"):
            return "REJECT"

        if total_score >= settings.TRUST_SCORE_ACCEPT:
            return "ACCEPT"
        elif total_score >= settings.TRUST_SCORE_FLAG:
            return "ACCEPT"  # Accept with LOW_TRUST_SCORE flag
        else:
            return "REJECT"
