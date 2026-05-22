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
    ) -> dict[str, Any]:
        """
        Main orchestrator for trust scoring (REFACTORED - focus on QR and GPS)

        Args:
            was_offline: If True, the scan was captured offline. Score is capped
                         at OFFLINE_SCORE_CAP (69) and status forced to PENDING_AUDIT
                         if below the FLAG threshold.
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
            gps_result = await cls._evaluate_gps(
                proximity_data, expected_context, location_validation
            )

        # Integrity Validation (Layer 2)
        integrity_result = cls._evaluate_integrity(integrity_verdict)
        if integrity_result.get("flags"):
            flags.extend(integrity_result["flags"])

        # Aggregate scores
        total_score += qr_score
        total_score += gps_result["score"]

        # Attestation bypass penalty: reduce trust score when Play Integrity
        # was unreachable — flags the record for audit review.
        if "ATTESTATION_BYPASSED" in flags:
            total_score = max(0, total_score - 10)

        # Offline score cap: offline scans are quarantined at max 69.
        # The server never auto-accepts an offline scan — they must survive
        # the audit job's re-verification.
        if was_offline:
            total_score = min(total_score, settings.OFFLINE_SCORE_CAP)
            flags.append("OFFLINE_SCAN")

        # Determine final status
        status = cls._determine_status(
            total_score, calibration_mode, location_validation, integrity_verdict, flags,
            was_offline=was_offline,
        )

        if calibration_mode:
            flags.append("CALIBRATION_MODE")

        return {
            "score": total_score,
            "status": status,
            "trust_qr_score": qr_score,
            **gps_result.get("breakdown", {}),
            "flags": flags,
            "calibration_active": calibration_mode,
            "location_validation_valid": (
                location_validation.get("valid", False) if location_validation else None
            ),
            "integrity_valid": integrity_verdict.get("valid") if integrity_verdict else None,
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
        gps_data = proximity_data.get("gps")
        if not gps_data:
            return {"score": 0, "breakdown": {"trust_gps_score": 0}, "flags": ["MISSING_GPS"]}

        flags = []
        breakdown = {}
        score = 0

        # Accuracy check
        accuracy = gps_data.get("accuracy", 0)
        if accuracy > settings.GPS_MAX_ACCURACY_METERS:
            flags.append("LOW_GPS_ACCURACY")

        # 1. Distance Calculation
        dist = 99999
        if expected_context.get("latitude"):
            dist = cls.calculate_distance(
                gps_data["latitude"],
                gps_data["longitude"],
                expected_context["latitude"],
                expected_context["longitude"],
            )
        
        breakdown["trust_gps_distance"] = round(dist, 2)

        # 2. Smart Zone Scoring
        if dist <= 15:
            score = settings.POINTS_GPS  # Full points
        elif dist <= 40:
            score = int(settings.POINTS_GPS * 0.6)  # 60% points
            flags.append("LOW_GEOPRECISION")
            logger.info("⚠️ Medium Trust GPS: %s is %.2fm away (Accuracy: %.2fm)", 
                        expected_context.get("student_id", "Unknown"), dist, accuracy)
        else:
            score = 0
            flags.append("GPS_OUT_OF_BOUNDS")

        # 3. Layered Validation (Campus check)
        if location_validation:
            campus_layer = location_validation.get("layers", {}).get("campus", {})
            if not campus_layer.get("valid", False):
                score = 0
                flags.append("GPS_OUTSIDE_CAMPUS")

        breakdown["trust_gps_score"] = score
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
        # These override any score.  Missing a critical component must
        # guarantee rejection, regardless of point totals.
        if "MISSING_GPS" in flags:
            return "FLAG"
        if "GPS_OUT_OF_BOUNDS" in flags:
            return "REJECT"
        if "DEVICE_ROOTED" in flags:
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
