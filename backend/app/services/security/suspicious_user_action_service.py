"""
Suspicious User Action Service — The "Action Engine"

This module bridges detection and enforcement.

AnomalyDetectionService and AnomalyService return *flags*. This service
consumes those flags and takes the appropriate *automated action* so
no manual admin intervention is needed for high-severity threats.

Severity Ladder
---------------
LOW     → Log to Firestore + email admin. No user disruption.
HIGH    → Suspend account (status=BLOCKED) + revoke all active tokens
          via user-level Redis kill switch + log security event.
CRITICAL → Same as HIGH + call Firebase Admin to revoke all refresh
           tokens server-side (true "sign out all devices").

Integration
-----------
Call ``SuspiciousUserActionService.enforce()`` from AttendanceService
(and anywhere else anomaly flags are produced) using asyncio.create_task()
so it runs in the background without adding latency to the caller.
"""

import asyncio
import logging
from datetime import datetime
from typing import Optional

from app.core.config import settings
from app.core.firebase import SERVER_TIMESTAMP, db
from app.services.monitoring.audit_service import AuditService
from app.services.auth.token_blacklist_service import TokenBlacklistService

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Severity mapping
# Each flag → (severity, human-readable description)
# ---------------------------------------------------------------------------
_FLAG_SEVERITY: dict[str, tuple[str, str]] = {
    # Attendance fraud flags (from AnomalyDetectionService)
    "SHARED_DEVICE_DETECTION": (
        "HIGH",
        "Multiple students submitted attendance using the same device in a single session.",
    ),
    "GPS_CLONING_DETECTION": (
        "HIGH",
        "Identical GPS coordinates detected across multiple students — possible spoofing.",
    ),
    # Pattern fraud flags (from AnomalyService.analyze_fraud_patterns)
    "impossible_travel": (
        "CRITICAL",
        "Attendance submitted from two different locations within 5 minutes — impossible travel.",
    ),
    "trust_degradation": (
        "LOW",
        "Student trust score has dropped significantly over recent submissions.",
    ),
}

_SEVERITY_RANK = {"LOW": 0, "MEDIUM": 1, "HIGH": 2, "CRITICAL": 3}


class SuspiciousUserActionService:
    """
    Converts anomaly flags into automated enforcement actions.

    All public methods are designed to run as background tasks:
        asyncio.create_task(SuspiciousUserActionService.enforce(...))
    """

    @staticmethod
    async def enforce(
        student_id: str,
        uid: str,
        flags: list[str],
        session_id: str,
        role: str = "student",
    ) -> None:
        """
        Main entry point. Evaluate all flags and apply the highest-severity action.

        Args:
            student_id: The application-level user ID (e.g. roll number or email).
            uid:        The Firebase UID — used for token revocation.
            flags:      List of anomaly flag strings from detection services.
            session_id: The attendance session ID where the flags were raised.
            role:       User role, used for audit logging.
        """
        if not flags:
            return

        logger.warning(
            "⚠️  Action Engine triggered for student=%s uid=%s flags=%s session=%s",
            student_id,
            uid,
            flags,
            session_id,
        )

        # Determine the highest severity across all flags
        max_severity = "LOW"
        flag_details: list[dict] = []

        for flag in flags:
            sev, description = _FLAG_SEVERITY.get(flag, ("LOW", f"Unknown flag: {flag}"))
            flag_details.append({"flag": flag, "severity": sev, "description": description})
            if _SEVERITY_RANK.get(sev, 0) > _SEVERITY_RANK.get(max_severity, 0):
                max_severity = sev

        # Dispatch to the appropriate enforcement tier
        if max_severity == "LOW":
            await SuspiciousUserActionService._action_log_and_notify(
                student_id, uid, flags, flag_details, session_id, role
            )
        elif max_severity in ("HIGH", "CRITICAL"):
            await SuspiciousUserActionService._action_suspend_and_revoke(
                student_id,
                uid,
                flags,
                flag_details,
                session_id,
                role,
                revoke_firebase=(max_severity == "CRITICAL"),
            )

    # -----------------------------------------------------------------------
    # Enforcement Tiers
    # -----------------------------------------------------------------------

    @staticmethod
    async def _action_log_and_notify(
        student_id: str,
        uid: str,
        flags: list[str],
        flag_details: list[dict],
        session_id: str,
        role: str,
    ) -> None:
        """
        LOW severity action:
        - Log a security event to Firestore (visible on Admin Dashboard).
        - Send email notification to admin.
        - Student is NOT disrupted.
        """
        from app.schemas.security_schema import SecurityEventCreate
        from app.services.security.security_alert_service import SecurityAlertService

        description = "; ".join(d["description"] for d in flag_details)
        event = SecurityEventCreate(
            event_type="ANOMALY_DETECTED_LOW",
            user_id=student_id,
            role=role,
            description=description,
            severity="LOW",
            metadata={
                "flags": flags,
                "session_id": session_id,
                "uid": uid,
                "auto_action": "none",
            },
        )
        await SecurityAlertService.log_and_notify(event)
        logger.info(
            "LOW: Security event logged for student=%s flags=%s (no action taken)",
            student_id,
            flags,
        )

    @staticmethod
    async def _action_suspend_and_revoke(
        student_id: str,
        uid: str,
        flags: list[str],
        flag_details: list[dict],
        session_id: str,
        role: str,
        revoke_firebase: bool = False,
    ) -> None:
        """
        HIGH / CRITICAL severity action:
        1. Set user status to BLOCKED in Firestore.
        2. Set user-level Redis kill switch (revoke_all_user_tokens).
        3. Log and notify admin with CRITICAL severity.
        4. (CRITICAL only) Revoke all Firebase refresh tokens server-side.

        This typically completes in < 200 ms and runs in the background.
        """
        from app.schemas.security_schema import SecurityEventCreate
        from app.services.security.security_alert_service import SecurityAlertService

        severity_label = "CRITICAL" if revoke_firebase else "HIGH"

        # --- 1. Suspend account in Firestore ---
        try:
            user_ref = db.collection("users").document(student_id)
            user_doc = await user_ref.get()

            if user_doc.exists:
                from app.core.constants import AccountStatus

                await user_ref.update(
                    {
                        "account_status": AccountStatus.BLOCKED,
                        "status": AccountStatus.BLOCKED,  # legacy — dual-write during migration
                        "blocked_at": SERVER_TIMESTAMP,
                        "blocked_reason": f"Auto-suspended by security engine: {', '.join(flags)}",
                        "blocked_by": "SYSTEM",
                        "updated_at": SERVER_TIMESTAMP,
                    }
                )
                logger.warning(
                    "🚫 BLOCKED: User %s suspended in Firestore (flags=%s)",
                    student_id,
                    flags,
                )
            else:
                logger.error(
                    "Action Engine: Could not find user document for %s to suspend.",
                    student_id,
                )
        except Exception as e:
            logger.error("Action Engine: Firestore suspend failed for %s: %s", student_id, e)

        # --- 2. Global token revocation via Redis kill switch ---
        try:
            await TokenBlacklistService.revoke_all_user_tokens(
                uid=uid,
                ttl_seconds=settings.JWT_EXPIRES_IN,
            )
        except Exception as e:
            logger.error("Action Engine: Redis revocation failed for uid=%s: %s", uid, e)

        # --- 3. Log security event + notify admin ---
        try:
            description = "; ".join(d["description"] for d in flag_details)
            event = SecurityEventCreate(
                event_type=f"AUTO_SUSPENSION_{severity_label}",
                user_id=student_id,
                role=role,
                description=(f"Account automatically suspended. {description}"),
                severity=severity_label,
                metadata={
                    "flags": flags,
                    "session_id": session_id,
                    "uid": uid,
                    "auto_action": "ACCOUNT_BLOCKED + TOKEN_REVOKED",
                    "firebase_revoked": revoke_firebase,
                },
            )
            await SecurityAlertService.log_and_notify(event)
        except Exception as e:
            logger.error("Action Engine: Security event logging failed: %s", e)

        # --- 4. (CRITICAL only) Firebase server-side token revocation ---
        if revoke_firebase:
            try:
                from firebase_admin import auth as firebase_auth

                # This invalidates all existing refresh tokens for this UID.
                # The user must re-authenticate from scratch on all devices.
                firebase_auth.revoke_refresh_tokens(uid)
                logger.warning("🔴 CRITICAL: Firebase refresh tokens revoked for uid=%s", uid)
                await AuditService.log_action(
                    actor_id="SYSTEM",
                    action_type="FIREBASE_TOKENS_REVOKED",
                    resource="AUTH",
                    resource_id=student_id,
                    details={"uid": uid, "flags": flags, "session_id": session_id},
                )
            except Exception as e:
                logger.error(
                    "Action Engine: Firebase token revocation failed for uid=%s: %s", uid, e
                )

        logger.warning(
            "✅ Action Engine complete: student=%s | severity=%s | actions=BLOCK+REVOKE",
            student_id,
            severity_label,
        )
