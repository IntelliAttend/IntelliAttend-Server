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
from app.services.security.location_validation_service import LocationValidationService

logger = logging.getLogger(__name__)
tracer = trace.get_tracer(__name__)


class TrustEngine:
    """
    Computes trust score based on GPS Geofence and Dynamic QR signals (v3.2).
    """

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
        integrity_verdict: dict[str, Any] | None = None,
        was_offline: bool = False,
        t3_data: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """
        Main orchestrator for trust scoring (v7.0 - includes T-3, Pedometer, and Shadow Trail)
        """
        total_score = 0
        breakdown = {}
        flags = []
        calibration_mode = expected_context.get("calibration_mode", False)

        # Evaluate individual signals
        with tracer.start_as_current_span("evaluate_qr"):
            qr_score = cls._evaluate_qr(qr_valid)

        with tracer.start_as_current_span("evaluate_gps"):
            gps_result = await cls._evaluate_gps(
                proximity_data, expected_context, None
            )

        # Pedometer & T-3 Anchor (Layer 1.5)
        pedometer_score = 0
        t3_score = 0
        if t3_data:
            pedometer_score = cls._evaluate_pedometer(t3_data, was_offline)
            t3_score = cls._evaluate_t3_anchor(t3_data, expected_context)
            if "STATIONARY_SCAN" in t3_data.get("flags", []):
                flags.append("STATIONARY_SCAN")
            if "T3_ANCHOR_MISMATCH" in t3_data.get("flags", []):
                flags.append("T3_ANCHOR_MISMATCH")

        # Shadow Trail (Layer 1.6)
        shadow_score = cls._evaluate_shadow_trail(proximity_data.get("shadow_trail", []), expected_context)
        if shadow_score < 0:
            flags.append("SHADOW_TRAIL_OUT_OF_BOUNDS")

        # Integrity Validation (Layer 2)
        integrity_result = cls._evaluate_integrity(integrity_verdict)
        if integrity_result.get("flags"):
            flags.extend(integrity_result["flags"])

        # Aggregate scores
        total_score += qr_score
        total_score += gps_result["score"]
        total_score += pedometer_score
        total_score += t3_score
        total_score += max(0, shadow_score)

        # Attestation bypass penalty
        if "ATTESTATION_BYPASSED" in flags:
            total_score = max(0, total_score - 10)

        # Offline score cap
        if was_offline:
            total_score = min(total_score, settings.OFFLINE_SCORE_CAP)
            flags.append("OFFLINE_SCAN")

        # Determine final status
        status = cls._determine_status(
            total_score, calibration_mode, None, integrity_verdict, flags,
            was_offline=was_offline,
        )

        if calibration_mode:
            flags.append("CALIBRATION_MODE")

        return {
            "score": total_score,
            "status": status,
            "trust_qr_score": qr_score,
            "trust_pedometer_score": pedometer_score,
            "trust_t3_score": t3_score,
            **gps_result.get("breakdown", {}),
            "flags": flags,
            "calibration_active": calibration_mode,
            "integrity_valid": integrity_verdict.get("valid") if integrity_verdict else None,
        }

    @staticmethod
    def _evaluate_pedometer(t3_data: dict[str, Any], was_offline: bool) -> int:
        """
        Evaluate pedometer signal.
        Student should have walked some steps between T-3 and Scan.
        If delta is 0, they might be using a stationary spoofing device.
        """
        delta = t3_data.get("pedometer_delta")
        if delta is None:
            return 0
        
        # 10 steps minimum to avoid "STATIONARY_SCAN" flag
        if delta < 10:
            t3_data.setdefault("flags", []).append("STATIONARY_SCAN")
            return 5 # Minimal points for presence but suspicious
        
        return 15 # Full points for verified movement

    @classmethod
    def _evaluate_t3_anchor(cls, t3_data: dict[str, Any], expected_context: dict[str, Any]) -> int:
        """
        Evaluate T-3 Anchor GPS.
        The student should have been near the room at T-3.
        """
        try:
            t3_lat = t3_data.get("t3_lat")
            t3_lng = t3_data.get("t3_lng")
            
            if t3_lat is None or t3_lng is None:
                return 0
                
            dist = cls.calculate_distance(
                float(t3_lat), float(t3_lng),
                float(expected_context.get("latitude", 0)),
                float(expected_context.get("longitude", 0))
            )
            
            # T-3 anchor should be within 100m (student arriving at classroom)
            if dist <= 100:
                return 10
            else:
                t3_data.setdefault("flags", []).append("T3_ANCHOR_MISMATCH")
                return 0
        except Exception as e:
            logger.error("Error evaluating T3 anchor: %s", e, exc_info=True)
            return 0

    @classmethod
    def _evaluate_shadow_trail(cls, trail: list[dict], expected_context: dict[str, Any]) -> int:
        """
        Evaluate Shadow Trail (Breadcrumbs).
        Rule: A student may walk away (e.g., restroom) but must return.
        We evaluate the LAST coordinate in the trail.
        If the last coordinate is inside the geofence -> Valid.
        If the last coordinate is outside -> FRAUD.
        """
        try:
            if not trail:
                return 0
                
            room_lat = expected_context.get("latitude")
            room_lng = expected_context.get("longitude")
            radius = expected_context.get("radius_meters", 50)
            
            if not room_lat or not room_lng:
                return 0
                
            # Extract the last point closest to the session end
            last_point = trail[-1]
            
            dist = cls.calculate_distance(
                float(last_point["lat"]), float(last_point["lng"]),
                float(room_lat), float(room_lng)
            )
            
            if dist > radius * 3: # 3x buffer for general campus area return
                return -50 # Critical penalty: Student left and never returned
                
            return 10 # Bonus: Student returned to the session area
        except Exception as e:
            logger.error("Error evaluating shadow trail: %s", e, exc_info=True)
            return 0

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
        return settings.POINTS_QR if qr_valid else 0

    @classmethod
    async def _evaluate_gps(
        cls,
        proximity_data: dict[str, Any],
        expected_context: dict[str, Any],
        location_validation: dict[str, Any] | None,
    ) -> dict[str, Any]:
        """
        Evaluate GPS signal with Smart Zones (v6.0):
        - Inner Zone (<15m): 100 points
        - Buffer Zone (15m-40m): 60 points + flag
        - Outer Zone (>40m): 0 points
        """
        try:
            gps_data = proximity_data.get("gps") if isinstance(proximity_data, dict) else None
            if not gps_data or not isinstance(gps_data, dict):
                return {"score": 0, "breakdown": {"trust_gps_score": 0}, "flags": ["MISSING_GPS"]}

            flags = []
            breakdown = {}
            score = 0

            # Accuracy check
            accuracy = gps_data.get("accuracy") or 0
            try:
                accuracy = float(accuracy)
            except (ValueError, TypeError):
                accuracy = 9999.0
            
            if accuracy > settings.GPS_MAX_ACCURACY_METERS:
                flags.append("LOW_GPS_ACCURACY")

            # 1. Distance Calculation
            dist = 99999.0
            if expected_context and isinstance(expected_context, dict) and expected_context.get("latitude") and expected_context.get("longitude"):
                try:
                    dist = cls.calculate_distance(
                        float(gps_data["latitude"]),
                        float(gps_data["longitude"]),
                        float(expected_context["latitude"]),
                        float(expected_context["longitude"]),
                    )
                except (KeyError, ValueError, TypeError) as ex:
                    logger.warning("Failed to calculate distance due to malformed coordinate types: %s", ex)
                    dist = 99999.0
            
            breakdown["trust_gps_distance"] = round(dist, 2) if dist != 99999.0 else None

            # 2. Smart Zone Scoring
            geofence_radius = expected_context.get("radius_meters", 200)
            inner_zone = min(geofence_radius * 0.3, 50)
            buffer_zone = min(geofence_radius * 0.8, 200)
            if dist <= inner_zone:
                score = settings.POINTS_GPS
            elif dist <= buffer_zone:
                score = int(settings.POINTS_GPS * 0.6)
                flags.append("LOW_GEOPRECISION")
                logger.info("Medium Trust GPS: %s is %.2fm away (Accuracy: %.2fm, buffer=%dm)", 
                            expected_context.get("student_id", "Unknown"), dist, accuracy, buffer_zone)
            else:
                score = int(settings.POINTS_GPS * 0.3)
                flags.append("GPS_OUT_OF_BOUNDS")

            # 3. Layered Validation (Campus check)
            if location_validation and isinstance(location_validation, dict):
                campus_layer = location_validation.get("layers", {}).get("campus", {})
                if not campus_layer.get("valid", False):
                    score = 0
                    flags.append("GPS_OUTSIDE_CAMPUS")

            breakdown["trust_gps_score"] = score
            return {"score": score, "breakdown": breakdown, "flags": flags}
        except Exception as e:
            logger.error("Error evaluating GPS trust score: %s", e, exc_info=True)
            return {"score": 0, "breakdown": {"trust_gps_score": 0}, "flags": ["GPS_EVALUATION_ERROR"]}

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
        if integrity_verdict.get("attestation_bypassed", False):
            flags.append("ATTESTATION_BYPASSED")

        return {"flags": flags}

    @staticmethod
    def _determine_status(
        total_score: int,
        calibration_mode: bool,
        location_validation: dict[str, Any] | None,
        integrity_verdict: dict[str, Any] | None = None,
        flags: list[str] | None = None,
        was_offline: bool = False,
    ) -> str:
        """
        Determine final acceptance status

        Args:
            total_score: Aggregated trust score
            calibration_mode: Whether in calibration mode
            location_validation: Hierarchical validation result
            integrity_verdict: Play Integrity result
            flags: Trust evaluation flags
            was_offline: If True, scan is quarantined as PENDING_AUDIT

        Returns:
            "ACCEPT", "FLAG", "REJECT", or "PENDING_AUDIT"
        """
        if calibration_mode:
            return "ACCEPT"

        # Critical: Play Integrity failure can override score based on should_block
        if integrity_verdict and integrity_verdict.get("should_block"):
            logger.warning(
                "Rejecting due to Play Integrity failure: %s", integrity_verdict.get("reason")
            )
            return "REJECT"

        # Critical: Hierarchical validation failure overrides score
        if location_validation and not location_validation.get("valid"):
            return "REJECT"

        flags = flags or []

        # ── Hard Vetoes ────────────────────────────────────────────
        if "MISSING_GPS" in flags:
            return "FLAG"
        if "DEVICE_ROOTED" in flags:
            return "REJECT"
        if "GPS_OUTSIDE_CAMPUS" in flags:
            return "REJECT"

        # ── Offline Quarantine ─────────────────────────────────────
        # Offline scans cannot auto-accept. They are quarantined and
        # re-verified by the hourly audit job. If the score is high
        # enough, they get FLAG status (still needs audit).
        if was_offline:
            return "PENDING_AUDIT"

        if total_score >= settings.TRUST_SCORE_ACCEPT:
            return "ACCEPT"
        elif total_score >= settings.TRUST_SCORE_FLAG:
            return "FLAG"
        else:
            return "REJECT"
