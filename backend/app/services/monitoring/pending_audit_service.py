"""
Pending Audit Service — re-verifies offline scans quarantined as PENDING_AUDIT.

Called by:
  1. POST /api/v1/attendance/audit/pending (admin/manual trigger)
  2. Background loop in main.py (periodic auto-audit)

Lifecycle:
  1. Load each pending scan from the PendingAudit Firestore collection
  2. Re-verify: ECDSA signature, monotonic math
  3. All pass → promote to PRESENT
  4. Any fail → mark as REJECTED with reason
  5. Hard SLA: nothing stays PENDING_AUDIT past 24 hours (→ ESCALATED)
"""

import logging
from typing import Any

from google.cloud.firestore_v1.base_query import FieldFilter

logger = logging.getLogger(__name__)

_MAX_AGE_MS = 24 * 60 * 60 * 1000


async def process_pending_audits() -> dict[str, int]:
    """
    Process all PENDING_AUDIT scans in the PendingAudit collection.

    Returns a summary dict with counts of promoted, rejected, escalated, errors.
    """
    from app.core.firebase import SERVER_TIMESTAMP, db
    from app.services.security.keystore_service import KeystoreService
    from app.services.system.monotonic_service import MonotonicService

    now = int(__import__("time").time() * 1000)

    pending_query = db.collection("PendingAudit").where(filter=FieldFilter("status", "==", "PENDING_AUDIT"))
    result: dict[str, int] = {"promoted": 0, "rejected": 0, "escalated": 0, "errors": 0}

    async for doc in pending_query.stream():
        try:
            scan = doc.to_dict()
            age_ms = now - (scan.get("recorded_at_ms") or scan.get("timestamp", now))
            att_doc_id = scan.get("attendance_doc_id")

            if age_ms > _MAX_AGE_MS:
                await doc.reference.update({
                    "status": "ESCALATED",
                    "reject_reason": "PENDING_AUDIT_MAX_AGE_EXCEEDED",
                    "audited_at": SERVER_TIMESTAMP,
                })
                if att_doc_id:
                    try:
                        await db.collection("student_attendance").document(att_doc_id).update({
                            "status": "ESCALATED",
                            "reject_reason": "PENDING_AUDIT_MAX_AGE_EXCEEDED",
                            "audited_at": SERVER_TIMESTAMP,
                        })
                    except Exception:
                        logger.warning("Failed to escalate student_attendance %s", att_doc_id)
                result["escalated"] += 1
                continue

            checks_passed = True
            reject_reasons: list[str] = []

            if scan.get("gate0_signed"):
                signature = scan.get("signature") or scan.get("gate0_signature")
                nonce = scan.get("nonce") or scan.get("gate0_nonce")
                gps = scan.get("scan_coordinates") or {}
                sig_ok = await KeystoreService.verify_scan_signature(
                    roll_number=scan.get("student_id", ""),
                    session_id=scan.get("session_id", ""),
                    nonce=nonce or "",
                    lat=gps.get("lat", 0),
                    lng=gps.get("lng", 0),
                    monotonic_timestamp_ms=scan.get("monotonic_timestamp_ms", 0),
                    platform=scan.get("platform", "android"),
                    signature_hex=signature or "",
                )
                if not sig_ok:
                    checks_passed = False
                    reject_reasons.append("SIG_REVERIFY_FAILED")

            monotonic_ts = scan.get("monotonic_timestamp_ms")
            if monotonic_ts:
                monotonic_result = await MonotonicService.verify(
                    roll_number=scan.get("student_id", ""),
                    monotonic_timestamp_ms=monotonic_ts,
                    reboot_seq=scan.get("reboot_seq", 1),
                    platform=scan.get("platform", "android"),
                    ingress_time_ms=now,
                    client_timestamp_ms=scan.get("client_timestamp_ms"),
                )
                if not monotonic_result.get("valid", False):
                    checks_passed = False
                    reject_reasons.append("MONOTONIC_REVERIFY_FAILED")

            if checks_passed:
                await doc.reference.update({
                    "status": "PROMOTED",
                    "audited_at": SERVER_TIMESTAMP,
                    "audit_message": "All checks passed on re-verification",
                })
                if att_doc_id:
                    try:
                        await db.collection("student_attendance").document(att_doc_id).update({
                            "status": "PRESENT",
                            "audited_at": SERVER_TIMESTAMP,
                        })
                    except Exception:
                        logger.warning("Failed to promote student_attendance %s", att_doc_id)
                result["promoted"] += 1
            else:
                await doc.reference.update({
                    "status": "REJECTED",
                    "reject_reason": "; ".join(reject_reasons),
                    "audited_at": SERVER_TIMESTAMP,
                })
                if att_doc_id:
                    try:
                        await db.collection("student_attendance").document(att_doc_id).update({
                            "status": "REJECTED",
                            "reject_reason": "; ".join(reject_reasons),
                            "audited_at": SERVER_TIMESTAMP,
                        })
                    except Exception:
                        logger.warning("Failed to reject student_attendance %s", att_doc_id)
                result["rejected"] += 1

        except Exception as e:
            logger.error("Pending audit error for doc %s: %s", doc.id, e)
            result["errors"] += 1

    return result
