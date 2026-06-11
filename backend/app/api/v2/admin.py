"""
V2 Admin API — Administrative Command Center with Three-Axis RBAC Partitioning.

Every endpoint:
  • Is guarded by a clearance axis dependency (verify_clearance_axis)
  • Logs the action as an immutable block to the admin_audit_log collection
  • Captures actor IP, user agent, and admin token ID for full traceability
"""

import logging
import time

from fastapi import APIRouter, Depends, HTTPException, Request

from app.core.firebase import SERVER_TIMESTAMP, db
from app.core.rbac.clearance import ClearanceContext, verify_clearance_axis
from app.schemas.admin_v2_schema import (
    AccountLiftSuspensionRequest,
    AccountSuspendRequest,
    AdminAuditLogEntry,
    AttendanceMarginUpdate,
    ClearFlagRequest,
    CohortAnalyticsResponse,
    DeviceUnbindRequest,
    PoisonPillRecord,
    ProxyClusterResponse,
    QuarantinePromoteRequest,
    RedisFailoverRequest,
    RevokeUserRequest,
    SecurityWeightUpdate,
    SystemConfigResponse,
    SystemConfigUpdate,
)
from app.services.infra.config_watcher import get_trust_config

logger = logging.getLogger(__name__)
router = APIRouter()

# ── Audit helper ───────────────────────────────────────────────────────────

ADMIN_AUDIT_COLLECTION = "admin_audit_log"


async def _log_admin_action(
    actor_id: str,
    actor_axis: str,
    action_type: str,
    resource: str,
    resource_id: str,
    details: dict | None = None,
    request: Request | None = None,
) -> str:
    """Write an immutable audit block for every admin action.

    Captures: actor_id, actor_role, action_type, resource, resource_id,
    structured details, IP address, user agent, and server timestamp.
    """
    entry = AdminAuditLogEntry(
        actor_id=actor_id,
        actor_axis=actor_axis,
        action_type=action_type.upper(),
        resource=resource.upper(),
        resource_id=resource_id,
        details=details or {},
        ip_address=request.client.host if request and request.client else "unknown",
        user_agent=request.headers.get("user-agent", "unknown") if request else "unknown",
        recorded_at_ms=int(time.time() * 1000),
    )
    try:
        _, doc_ref = await db.collection(ADMIN_AUDIT_COLLECTION).add(entry.model_dump())
        return doc_ref.id
    except Exception as e:
        logger.critical("FAILED TO WRITE ADMIN AUDIT LOG: %s", e)
        return ""


def _admin_error(message: str, status_code: int = 400) -> HTTPException:
    return HTTPException(status_code=status_code, detail=message)


# ═══════════════════════════════════════════════════════════════════════════
# AXIS A: SUPER ADMINISTRATOR (Infrastructure Sovereignty)
# ═══════════════════════════════════════════════════════════════════════════


@router.get("/infrastructure/config", tags=["V2 Admin — Axis A"])
async def get_system_config(
    raw_request: Request,
    ctx: ClearanceContext = Depends(verify_clearance_axis(
        required_axis=["infra"],
        required_scopes=["settings:read"],
        min_clearance=3,
    )),
):
    """View current system-wide trust engine configuration."""
    config = await get_trust_config()
    await _log_admin_action(
        actor_id=ctx.uid, actor_axis=ctx.clearance_axis or "infra",
        action_type="READ", resource="CONFIG", resource_id="trust_engine",
        details={"config_keys": list(config.keys())},
        request=raw_request,
    )
    return config


@router.post("/infrastructure/config", response_model=SystemConfigResponse)
async def update_system_config(
    data: SystemConfigUpdate,
    raw_request: Request,
    ctx: ClearanceContext = Depends(verify_clearance_axis(
        required_axis=["infra"],
        required_scopes=["settings:write"],
        min_clearance=3,
    )),
):
    """Update global trust engine configuration parameters.

    Only keys explicitly set in the request body are modified.
    Persisted to Firestore configs/trust_engine — picked up live by
    the ConfigWatcher's on_snapshot listener.
    """
    applied = {}
    try:
        doc_ref = db.collection("configs").document("trust_engine")
        doc = await doc_ref.get()
        current = doc.to_dict() if doc.exists else {}

        updates = {}
        if data.play_integrity_required is not None:
            updates["play_integrity_required"] = data.play_integrity_required
            applied["play_integrity_required"] = data.play_integrity_required
        if data.gps_geofence_radius_meters is not None:
            updates["gps_geofence_radius_meters"] = data.gps_geofence_radius_meters
            applied["gps_geofence_radius_meters"] = data.gps_geofence_radius_meters
        if data.trust_score_accept_threshold is not None:
            updates["trust_score_accept"] = data.trust_score_accept_threshold
            applied["trust_score_accept"] = data.trust_score_accept_threshold
        if data.maintenance_mode is not None:
            updates["maintenance_mode"] = data.maintenance_mode
            applied["maintenance_mode"] = data.maintenance_mode
        if data.force_redis_failover is not None:
            updates["force_redis_failover"] = data.force_redis_failover
            applied["force_redis_failover"] = data.force_redis_failover

        if updates:
            updates["config_version"] = current.get("config_version", 0) + 1
            updates["updated_by"] = ctx.uid
            updates["updated_at"] = SERVER_TIMESTAMP
            await doc_ref.set(updates, merge=True)
            applied["config_version"] = updates["config_version"]

        await _log_admin_action(
            actor_id=ctx.uid, actor_axis=ctx.clearance_axis or "infra",
            action_type="UPDATE", resource="CONFIG", resource_id="trust_engine",
            details={"applied": applied, "previous": {k: current.get(k) for k in applied}},
            request=raw_request,
        )
    except Exception as e:
        logger.error("Config update failed: %s", e)
        raise _admin_error(f"Config update failed: {e}", 500)

    return SystemConfigResponse(applied=applied, config_version=applied.get("config_version", 0))


@router.get("/infrastructure/redis-status")
async def get_redis_status(
    raw_request: Request,
    ctx: ClearanceContext = Depends(verify_clearance_axis(
        required_axis=["infra"],
        required_scopes=["settings:read"],
        min_clearance=3,
    )),
):
    """View current Redis cluster health and failover state."""
    from app.core import redis as redis_core

    redis_up = redis_core.redis_client is not None
    status_info = {"redis_available": redis_up, "failover_active": False}

    if redis_up:
        try:
            info = await redis_core.redis_client.info("server")
            status_info["redis_version"] = info.get("redis_version", "unknown")
            status_info["uptime_seconds"] = info.get("uptime_in_seconds", 0)
            status_info["connected_clients"] = info.get("connected_clients", 0)
            status_info["used_memory_human"] = info.get("used_memory_human", "unknown")
        except Exception as e:
            status_info["info_error"] = str(e)

    await _log_admin_action(
        actor_id=ctx.uid, actor_axis=ctx.clearance_axis or "infra",
        action_type="READ", resource="INFRA", resource_id="redis",
        request=raw_request,
    )
    return status_info


@router.post("/infrastructure/redis-failover")
async def toggle_redis_failover(
    data: RedisFailoverRequest,
    raw_request: Request,
    ctx: ClearanceContext = Depends(verify_clearance_axis(
        required_axis=["infra"],
        required_scopes=["settings:write"],
        min_clearance=3,
    )),
):
    """Force Redis failover cycle for infrastructure testing."""
    from app.core import redis as redis_core

    if data.action == "STATUS":
        return {"redis_available": redis_core.redis_client is not None}

    if data.action == "FAILOVER":
        if redis_core.redis_client:
            try:
                await redis_core.redis_client.close()
            except Exception:
                pass
            redis_core.redis_client = None
        await _log_admin_action(
            actor_id=ctx.uid, actor_axis=ctx.clearance_axis or "infra",
            action_type="FAILOVER", resource="INFRA", resource_id="redis",
            details={"action": "FAILOVER"},
            request=raw_request,
        )
        return {"status": "failover_initiated", "redis_available": False}

    if data.action == "RESTORE":
        from app.core.redis import init_redis
        await init_redis()
        await _log_admin_action(
            actor_id=ctx.uid, actor_axis=ctx.clearance_axis or "infra",
            action_type="RESTORE", resource="INFRA", resource_id="redis",
            details={"action": "RESTORE"},
            request=raw_request,
        )
        return {"status": "restore_initiated", "redis_available": redis_core.redis_client is not None}

    return {"error": "unknown_action"}


@router.post("/infrastructure/security-weights")
async def update_security_weights(
    data: SecurityWeightUpdate,
    raw_request: Request,
    ctx: ClearanceContext = Depends(verify_clearance_axis(
        required_axis=["infra"],
        required_scopes=["settings:write"],
        min_clearance=3,
    )),
):
    """Tune per-gate security weights and DEFCON level dynamically."""
    weights = {}
    if data.gate0_weight is not None:
        weights["gate0_weight"] = data.gate0_weight
    if data.gate1_weight is not None:
        weights["gate1_weight"] = data.gate1_weight
    if data.gate2_weight is not None:
        weights["gate2_weight"] = data.gate2_weight
    if data.gate3_weight is not None:
        weights["gate3_weight"] = data.gate3_weight
    if data.defcon_level is not None:
        weights["defcon_level"] = data.defcon_level

    if not weights:
        raise _admin_error("No weights provided")

    try:
        doc_ref = db.collection("configs").document("security_weights")
        await doc_ref.set(weights, merge=True)

        await _log_admin_action(
            actor_id=ctx.uid, actor_axis=ctx.clearance_axis or "infra",
            action_type="UPDATE", resource="SECURITY_WEIGHTS", resource_id="global",
            details=weights,
            request=raw_request,
        )
    except Exception as e:
        raise _admin_error(f"Weights update failed: {e}", 500)

    return {"applied": weights}


# ═══════════════════════════════════════════════════════════════════════════
# AXIS B: SECURITY OPERATIONS (Threat & Fraud Containment)
# ═══════════════════════════════════════════════════════════════════════════


@router.get("/security/events")
async def list_security_events(
    limit: int = 50,
    unresolved_only: bool = False,
    raw_request: Request = None,
    ctx: ClearanceContext = Depends(verify_clearance_axis(
        required_axis=["security"],
        required_scopes=["attendance:read"],
        min_clearance=1,
    )),
):
    """Live feed of security events from the security_logs collection."""
    from google.cloud.firestore import FieldFilter

    query = db.collection("security_logs").order_by("recorded_at", direction="DESCENDING")

    if unresolved_only:
        query = query.where(filter=FieldFilter("resolved", "==", False))

    events = []
    async for doc in query.limit(min(limit, 200)).stream():
        events.append({"id": doc.id, **doc.to_dict()})

    await _log_admin_action(
        actor_id=ctx.uid, actor_axis=ctx.clearance_axis or "security",
        action_type="READ", resource="SECURITY_EVENTS", resource_id="feed",
        details={"returned": len(events), "unresolved_only": unresolved_only},
        request=raw_request,
    )
    return {"events": events, "total": len(events)}


@router.get("/security/proxy-clusters")
async def list_proxy_clusters(
    raw_request: Request,
    ctx: ClearanceContext = Depends(verify_clearance_axis(
        required_axis=["security"],
        required_scopes=["attendance:read"],
        min_clearance=2,
    )),
):
    """Active proxy broadcast clusters — devices bound to multiple students."""
    from app.core.redis import redis_client as r

    clusters: list[dict] = []
    if not r:
        return {"clusters": [], "message": "Redis unavailable — proxy data not accessible"}

    try:
        keys = await r.keys("proxy:bind:*")
        for key in keys:
            members = await r.smembers(key)
            device_map: dict[str, list[str]] = {}
            for member in members:
                parts = member.split(":", 1)
                if len(parts) == 2:
                    sid, dev = parts
                    device_map.setdefault(dev, []).append(sid)

            for dev, students in device_map.items():
                if len(students) > 1:
                    session_id = key.split(":", 2)[-1] if ":" in key else key
                    clusters.append({
                        "session_id": session_id,
                        "device_fingerprint": dev,
                        "bound_students": students,
                        "detected_at_ms": int(time.time() * 1000),
                    })
    except Exception as e:
        logger.error("Proxy cluster scan failed: %s", e)

    await _log_admin_action(
        actor_id=ctx.uid, actor_axis=ctx.clearance_axis or "security",
        action_type="READ", resource="PROXY_CLUSTERS", resource_id="all",
        details={"clusters_found": len(clusters)},
        request=raw_request,
    )
    return {"clusters": clusters, "total": len(clusters)}


@router.post("/security/device/unbind")
async def unbind_device(
    data: DeviceUnbindRequest,
    raw_request: Request,
    ctx: ClearanceContext = Depends(verify_clearance_axis(
        required_axis=["security"],
        required_scopes=["attendance:approve"],
        min_clearance=2,
    )),
):
    """Atomic device unbinding — clears enrolled device_fingerprint from a student's profile."""
    from app.core.firebase import SERVER_TIMESTAMP, db
    from app.services.monitoring.audit_service import AuditService

    target_id = data.student_id.strip().lower()
    user_ref = db.collection("users").document(target_id)
    doc = await user_ref.get()

    if not doc.exists:
        raise _admin_error(f"User '{data.student_id}' not found", 404)

    current = doc.to_dict() or {}
    old_fp = current.get("device_fingerprint", "none")

    await user_ref.update({
        "device_fingerprint": "",
        "device_id": "",
        "device_unbound_at": SERVER_TIMESTAMP,
        "device_unbound_by": ctx.uid,
        "device_unbind_reason": data.reason,
        "permit_device_swap": True,
        "updated_at": SERVER_TIMESTAMP,
    })

    await _log_admin_action(
        actor_id=ctx.uid, actor_axis=ctx.clearance_axis or "security",
        action_type="DEVICE_UNBIND", resource="USER", resource_id=target_id,
        details={
            "previous_fingerprint": old_fp,
            "reason": data.reason,
            "unbound_by": ctx.uid,
        },
        request=raw_request,
    )

    logger.warning("DEVICE UNBOUND: %s by %s — fingerprint cleared", target_id, ctx.uid)
    return {
        "success": True,
        "student_id": target_id,
        "previous_fingerprint": old_fp,
        "message": f"Device binding cleared for {target_id}. Student must re-register.",
    }


@router.post("/security/account/suspend")
async def suspend_account(
    data: AccountSuspendRequest,
    raw_request: Request,
    ctx: ClearanceContext = Depends(verify_clearance_axis(
        required_axis=["security"],
        required_scopes=["attendance:approve"],
        min_clearance=3,
    )),
):
    """Suspend a student account — sets BLOCKED status and logs to security_logs."""
    from app.core.firebase import SERVER_TIMESTAMP, db
    from app.services.monitoring.audit_service import AuditService

    target_id = data.student_id.strip().lower()
    user_ref = db.collection("users").document(target_id)
    doc = await user_ref.get()

    if not doc.exists:
        raise _admin_error(f"User '{data.student_id}' not found", 404)

    await user_ref.update({
        "account_status": "BLOCKED",
        "suspended_at": SERVER_TIMESTAMP,
        "suspended_by": ctx.uid,
        "suspension_reason": data.reason,
        "suspension_duration_hours": data.duration_hours,
        "updated_at": SERVER_TIMESTAMP,
    })

    await db.collection("security_logs").add({
        "event_type": "ADMIN_SUSPENSION",
        "student_id": target_id,
        "severity": "HIGH",
        "reason": data.reason,
        "suspended_by": ctx.uid,
        "duration_hours": data.duration_hours,
        "recorded_at": SERVER_TIMESTAMP,
    })

    await _log_admin_action(
        actor_id=ctx.uid, actor_axis=ctx.clearance_axis or "security",
        action_type="ACCOUNT_SUSPEND", resource="USER", resource_id=target_id,
        details={"reason": data.reason, "duration_hours": data.duration_hours},
        request=raw_request,
    )

    logger.warning("ACCOUNT SUSPENDED: %s by %s — reason: %s", target_id, ctx.uid, data.reason)
    return {
        "success": True,
        "student_id": target_id,
        "status": "BLOCKED",
        "message": f"Account {target_id} suspended. Reason: {data.reason}",
    }


@router.post("/security/account/lift-suspension")
async def lift_suspension(
    data: AccountLiftSuspensionRequest,
    raw_request: Request,
    ctx: ClearanceContext = Depends(verify_clearance_axis(
        required_axis=["security"],
        required_scopes=["attendance:approve"],
        min_clearance=3,
    )),
):
    """Lift a BLOCKED status from a student account."""
    from app.core.firebase import SERVER_TIMESTAMP, db

    target_id = data.student_id.strip().lower()
    user_ref = db.collection("users").document(target_id)
    doc = await user_ref.get()

    if not doc.exists:
        raise _admin_error(f"User '{data.student_id}' not found", 404)

    await user_ref.update({
        "account_status": "ACTIVE",
        "unblocked_at": SERVER_TIMESTAMP,
        "unblocked_by": ctx.uid,
        "unblock_reason": data.reason,
        "updated_at": SERVER_TIMESTAMP,
    })

    await _log_admin_action(
        actor_id=ctx.uid, actor_axis=ctx.clearance_axis or "security",
        action_type="ACCOUNT_UNBLOCK", resource="USER", resource_id=target_id,
        details={"reason": data.reason},
        request=raw_request,
    )

    logger.info("ACCOUNT UNBLOCKED: %s by %s", target_id, ctx.uid)
    return {
        "success": True,
        "student_id": target_id,
        "status": "ACTIVE",
        "message": f"Suspension lifted for {target_id}.",
    }


@router.get("/security/poison-pills")
async def list_poison_pills(
    limit: int = 50,
    raw_request: Request = None,
    ctx: ClearanceContext = Depends(verify_clearance_axis(
        required_axis=["security"],
        required_scopes=["attendance:read"],
        min_clearance=2,
    )),
):
    """Live feed of incoming Poison Pill self-destruct reports."""
    from google.cloud.firestore import FieldFilter

    pills = []
    try:
        query = (
            db.collection("poison_pills")
            .order_by("received_at", direction="DESCENDING")
            .limit(min(limit, 200))
        )
        async for doc in query.stream():
            data = doc.to_dict() or {}
            pills.append(PoisonPillRecord(
                pill_id=doc.id,
                student_id=data.get("roll_number", data.get("student_id", "")),
                device_id=data.get("device_id", ""),
                reason=data.get("reason", ""),
                monotonic_timestamp_ms=data.get("monotonic_timestamp_ms", 0),
                received_at_ms=data.get("received_at_ms", 0),
                signature_hex=data.get("signature", data.get("signature_hex")),
            ).model_dump())
    except Exception as e:
        logger.error("Poison pill query failed: %s", e)

    await _log_admin_action(
        actor_id=ctx.uid, actor_axis=ctx.clearance_axis or "security",
        action_type="READ", resource="POISON_PILLS", resource_id="feed",
        details={"returned": len(pills)},
        request=raw_request,
    )
    return {"poison_pills": pills, "total": len(pills)}


# ═══════════════════════════════════════════════════════════════════════════
# AXIS C: ACADEMIC OPERATIONS (Faculty & Registry Governance)
# ═══════════════════════════════════════════════════════════════════════════


@router.post("/academic/quarantine/promote")
async def promote_quarantine(
    data: QuarantinePromoteRequest,
    raw_request: Request,
    ctx: ClearanceContext = Depends(verify_clearance_axis(
        required_axis=["academic"],
        required_scopes=["attendance:approve"],
        min_clearance=2,
    )),
):
    """Promote a PENDING_AUDIT record to PRESENT (or mark as absent).

    Queries the student_attendance collection for matching records and
    updates the status. Logs the override to admin_audit_log and
    security_logs for complete forensic traceability.
    """
    from google.cloud.firestore import FieldFilter

    target_student = data.student_id.strip().lower()
    matched = 0

    try:
        query = (
            db.collection("student_attendance")
            .where(filter=FieldFilter("student_id", "==", target_student))
            .where(filter=FieldFilter("session_id", "==", data.session_id))
        )
        async for doc in query.stream():
            current_status = doc.to_dict().get("status", "")
            if current_status == "pending_audit":
                await doc.reference.update({
                    "status": data.promote_to,
                    "overridden_by": ctx.uid,
                    "override_reason": data.reason,
                    "overridden_at": SERVER_TIMESTAMP,
                    "override_source": "admin_v2_quarantine_promote",
                })
                matched += 1
    except Exception as e:
        raise _admin_error(f"Quarantine promotion failed: {e}", 500)

    await _log_admin_action(
        actor_id=ctx.uid, actor_axis=ctx.clearance_axis or "academic",
        action_type="QUARANTINE_PROMOTE", resource="ATTENDANCE",
        resource_id=f"{target_student}/{data.session_id}",
        details={
            "student_id": target_student,
            "session_id": data.session_id,
            "promote_to": data.promote_to,
            "records_affected": matched,
            "reason": data.reason,
        },
        request=raw_request,
    )

    return {
        "success": True,
        "records_affected": matched,
        "message": f"{matched} pending_audit record(s) promoted to {data.promote_to}.",
    }


@router.post("/academic/quarantine/clear-flag")
async def clear_flag(
    data: ClearFlagRequest,
    raw_request: Request,
    ctx: ClearanceContext = Depends(verify_clearance_axis(
        required_axis=["academic"],
        required_scopes=["attendance:approve"],
        min_clearance=2,
    )),
):
    """Dismiss a low-severity anomaly flag without altering underlying crypto logs.

    Adds a 'cleared_flags' array to the attendance evidence document so the
    flag is no longer surfaced in the UI, while the original cryptographic
    log remains intact for forensic purposes.
    """
    from google.cloud.firestore import FieldFilter
    from google.cloud.firestore import firestore as _fs

    target_student = data.student_id.strip().lower()
    matched = 0

    try:
        query = (
            db.collection("student_attendance")
            .where(filter=FieldFilter("student_id", "==", target_student))
            .where(filter=FieldFilter("session_id", "==", data.session_id))
        )
        async for doc in query.stream():
            doc_data = doc.to_dict() or {}
            existing_flags = doc_data.get("flags", [])
            cleared = doc_data.get("cleared_flags", [])

            if data.flag in existing_flags and data.flag not in cleared:
                await doc.reference.update({
                    "cleared_flags": _fs.ArrayUnion([data.flag]),
                    "cleared_by": ctx.uid,
                    "cleared_reason": data.reason,
                    "cleared_at": SERVER_TIMESTAMP,
                })
                matched += 1
    except Exception as e:
        raise _admin_error(f"Flag clearance failed: {e}", 500)

    await _log_admin_action(
        actor_id=ctx.uid, actor_axis=ctx.clearance_axis or "academic",
        action_type="FLAG_CLEAR", resource="ATTENDANCE",
        resource_id=f"{target_student}/{data.session_id}",
        details={
            "student_id": target_student,
            "session_id": data.session_id,
            "flag": data.flag,
            "records_affected": matched,
            "reason": data.reason,
        },
        request=raw_request,
    )

    return {
        "success": True,
        "records_affected": matched,
        "flag": data.flag,
        "message": f"Flag '{data.flag}' cleared from {matched} record(s).",
    }


@router.get("/academic/cohort-analytics", response_model=CohortAnalyticsResponse)
async def get_cohort_analytics(
    department_id: str,
    raw_request: Request,
    ctx: ClearanceContext = Depends(verify_clearance_axis(
        required_axis=["academic"],
        required_scopes=["attendance:read"],
        min_clearance=1,
    )),
):
    """Predictive cohort analytics for a department.

    Computes mean/median/std of attendance ratios, counts at-risk students
    (ratio < 75%), and surfaces flagged anomalies.
    """
    import numpy as np
    from google.cloud.firestore import FieldFilter

    ratios: list[float] = []
    at_risk = 0
    anomalies: list[dict] = []

    try:
        section_query = (
            db.collection("sections")
            .where(filter=FieldFilter("department_id", "==", department_id))
        )
        section_ids: list[str] = []
        async for doc in section_query.stream():
            section_ids.append(doc.id)

        if not section_ids:
            return CohortAnalyticsResponse(
                department_id=department_id, total_students=0,
                attendance_mean=0.0, attendance_median=0.0, attendance_std=0.0,
                at_risk_count=0, flagged_anomalies=[],
            )

        student_query = (
            db.collection("users")
            .where(filter=FieldFilter("section_id", "in", section_ids[:30]))
        )
        student_ids: list[str] = []
        async for doc in student_query.stream():
            student_ids.append(doc.id)

        section_sessions: dict[str, int] = {}
        for sid in section_ids:
            sess_count = 0
            sess_q = (
                db.collection("sessions")
                .where(filter=FieldFilter("section_id", "==", sid))
            )
            async for _ in sess_q.stream():
                sess_count += 1
            section_sessions[sid] = sess_count

        total_students = len(student_ids)
        for stud_id in student_ids:
            attended = 0
            total = 0
            for sid in section_ids:
                total += section_sessions.get(sid, 0)

            att_q = (
                db.collection("student_attendance")
                .where(filter=FieldFilter("student_id", "==", stud_id))
                .where(filter=FieldFilter("status", "==", "present"))
            )
            async for _ in att_q.stream():
                attended += 1

            if total > 0:
                ratio = attended / total
                ratios.append(ratio)
                if ratio < 0.75:
                    at_risk += 1
            if attended == 0 and total > 0:
                anomalies.append({
                    "student_id": stud_id,
                    "type": "ZERO_ATTENDANCE",
                    "total_sessions": total,
                })

    except Exception as e:
        logger.error("Cohort analytics failed for dept %s: %s", department_id, e)

    await _log_admin_action(
        actor_id=ctx.uid, actor_axis=ctx.clearance_axis or "academic",
        action_type="READ", resource="COHORT_ANALYTICS",
        resource_id=department_id,
        details={"department_id": department_id, "students_analysed": len(ratios)},
        request=raw_request,
    )

    return CohortAnalyticsResponse(
        department_id=department_id,
        total_students=total_students,
        attendance_mean=round(float(np.mean(ratios)), 4) if ratios else 0.0,
        attendance_median=round(float(np.median(ratios)), 4) if ratios else 0.0,
        attendance_std=round(float(np.std(ratios)), 4) if ratios else 0.0,
        at_risk_count=at_risk,
        flagged_anomalies=anomalies,
    )


@router.post("/academic/attendance-margins")
async def update_attendance_margins(
    data: AttendanceMarginUpdate,
    raw_request: Request,
    ctx: ClearanceContext = Depends(verify_clearance_axis(
        required_axis=["academic"],
        required_scopes=["settings:write"],
        min_clearance=2,
    )),
):
    """Adjust department-specific attendance margin percentage."""
    try:
        dept_ref = db.collection("departments").document(data.department_id)
        doc = await dept_ref.get()
        if not doc.exists:
            raise _admin_error(f"Department '{data.department_id}' not found", 404)

        await dept_ref.update({
            "attendance_margin_percent": data.new_margin_percent,
            "margin_updated_by": ctx.uid,
            "margin_updated_at": SERVER_TIMESTAMP,
        })

        await _log_admin_action(
            actor_id=ctx.uid, actor_axis=ctx.clearance_axis or "academic",
            action_type="UPDATE", resource="DEPARTMENT", resource_id=data.department_id,
            details={
                "attendance_margin_percent": data.new_margin_percent,
                "previous": doc.to_dict().get("attendance_margin_percent"),
            },
            request=raw_request,
        )
    except HTTPException:
        raise
    except Exception as e:
        raise _admin_error(f"Margin update failed: {e}", 500)

    return {
        "success": True,
        "department_id": data.department_id,
        "attendance_margin_percent": data.new_margin_percent,
    }


# ═══════════════════════════════════════════════════════════════════════════
# Token Revocation (Live Kill-Switch)
# ═══════════════════════════════════════════════════════════════════════════

REDIS_BLACKLIST_PREFIX = "bl_token:"
REVOCATION_TTL_SECONDS = 3600  # 1 hour — covers max token lifetime


@router.post("/users/{uid}/revoke")
async def revoke_user_tokens(
    uid: str,
    data: RevokeUserRequest | None = None,
    raw_request: Request = None,
    ctx: ClearanceContext = Depends(verify_clearance_axis(
        required_axis=["security"],
        required_scopes=["attendance:approve"],
        min_clearance=3,
    )),
):
    """Revoke a user's active tokens and instantly blacklist their account.

    Flow:
      1. Sets `status: LOCKED` in Firestore user document (audit trail)
      2. Writes `uid` to Redis SET `bl_token:{uid}` with 3600s TTL
      3. Optionally calls `auth.revoke_refresh_tokens(uid)` for immediate
         Firebase token invalidation
      4. Logs the action to the admin audit log

    After this call, every subsequent API request with their Firebase ID
    token will be rejected by `verify_clearance_axis()` (403 Forbidden)
    for up to 1 hour, after which the next refresh cycle will issue new
    tokens that may still carry stale claims.
    """
    reason = data.reason if data else "Administrative revocation"

    # 1. Set Firestore user status to LOCKED (audit trail)
    user_ref = db.collection("users").document(uid)
    user_doc = await user_ref.get()

    if user_doc.exists:
        await user_ref.update({
            "account_status": "LOCKED",
            "revoked_at": SERVER_TIMESTAMP,
            "revoked_by": ctx.uid,
            "revocation_reason": reason,
            "updated_at": SERVER_TIMESTAMP,
        })
    else:
        logger.warning("User doc not found for uid=%s — skipping Firestore update", uid)

    # 2. Write UID to Redis blacklist with TTL
    from app.core.redis import redis_client as r
    if r:
        try:
            await r.set(f"{REDIS_BLACKLIST_PREFIX}{uid}", "1", ex=REVOCATION_TTL_SECONDS)
            logger.warning(
                "🔒 UID blacklisted in Redis: %s (TTL=%ds) by %s",
                uid, REVOCATION_TTL_SECONDS, ctx.uid,
            )
        except Exception as e:
            logger.error("Redis blacklist write failed for uid=%s: %s", uid, e)

    # 3. Immediately invalidate Firebase tokens
    try:
        from firebase_admin import auth as firebase_auth
        firebase_auth.revoke_refresh_tokens(uid)
        logger.warning("Firebase refresh tokens revoked for uid=%s", uid)
    except Exception as e:
        logger.error("Firebase revoke_refresh_tokens failed for uid=%s: %s", uid, e)

    # 4. Audit log
    await _log_admin_action(
        actor_id=ctx.uid, actor_axis=ctx.clearance_axis or "security",
        action_type="REVOKE", resource="USER", resource_id=uid,
        details={"reason": reason, "ttl_seconds": REVOCATION_TTL_SECONDS},
        request=raw_request,
    )

    return {
        "success": True,
        "uid": uid,
        "message": f"Tokens revoked for {uid}. Blacklist active for {REVOCATION_TTL_SECONDS}s.",
    }


# ═══════════════════════════════════════════════════════════════════════════
# Shared: Admin Audit Log Viewer
# ═══════════════════════════════════════════════════════════════════════════


@router.get("/audit-log")
async def list_admin_audit_log(
    limit: int = 100,
    actor_id: str | None = None,
    resource: str | None = None,
    raw_request: Request = None,
    ctx: ClearanceContext = Depends(verify_clearance_axis(
        required_axis=["infra", "security"],
        required_scopes=["attendance:read"],
        min_clearance=2,
    )),
):
    """View the immutable admin audit log with optional filtering."""
    from google.cloud.firestore import FieldFilter

    query = db.collection(ADMIN_AUDIT_COLLECTION).order_by("recorded_at_ms", direction="DESCENDING")

    if actor_id:
        query = query.where(filter=FieldFilter("actor_id", "==", actor_id))
    if resource:
        query = query.where(filter=FieldFilter("resource", "==", resource.upper()))

    entries = []
    async for doc in query.limit(min(limit, 500)).stream():
        entries.append({"id": doc.id, **doc.to_dict()})

    return {"entries": entries, "total": len(entries)}
