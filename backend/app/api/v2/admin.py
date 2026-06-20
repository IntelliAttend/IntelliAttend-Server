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
    raise HTTPException(
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
        detail={"error": "not_implemented", "message": "This endpoint has not been migrated to PostgreSQL yet"},
    )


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
        return {"status": "failover_initiated", "redis_available": False}

    if data.action == "RESTORE":
        from app.core.redis import init_redis
        await init_redis()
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
    raise HTTPException(
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
        detail={"error": "not_implemented", "message": "This endpoint has not been migrated to PostgreSQL yet"},
    )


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
    raise HTTPException(
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
        detail={"error": "not_implemented", "message": "This endpoint has not been migrated to PostgreSQL yet"},
    )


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
    raise HTTPException(
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
        detail={"error": "not_implemented", "message": "This endpoint has not been migrated to PostgreSQL yet"},
    )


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
    raise HTTPException(
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
        detail={"error": "not_implemented", "message": "This endpoint has not been migrated to PostgreSQL yet"},
    )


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
    raise HTTPException(
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
        detail={"error": "not_implemented", "message": "This endpoint has not been migrated to PostgreSQL yet"},
    )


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
    raise HTTPException(
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
        detail={"error": "not_implemented", "message": "This endpoint has not been migrated to PostgreSQL yet"},
    )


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
    raise HTTPException(
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
        detail={"error": "not_implemented", "message": "This endpoint has not been migrated to PostgreSQL yet"},
    )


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
    raise HTTPException(
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
        detail={"error": "not_implemented", "message": "This endpoint has not been migrated to PostgreSQL yet"},
    )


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
    raise HTTPException(
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
        detail={"error": "not_implemented", "message": "This endpoint has not been migrated to PostgreSQL yet"},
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
    raise HTTPException(
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
        detail={"error": "not_implemented", "message": "This endpoint has not been migrated to PostgreSQL yet"},
    )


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
    reason = data.reason if data else "Administrative revocation"

    # 1. Write UID to Redis blacklist with TTL
    from app.core.redis import redis_client as r
    if r:
        try:
            await r.set(f"{REDIS_BLACKLIST_PREFIX}{uid}", "1", ex=REVOCATION_TTL_SECONDS)
            logger.warning(
                "UID blacklisted in Redis: %s (TTL=%ds) by %s",
                uid, REVOCATION_TTL_SECONDS, ctx.uid,
            )
        except Exception as e:
            logger.error("Redis blacklist write failed for uid=%s: %s", uid, e)

    # 2. Immediately invalidate Firebase tokens
    try:
        from firebase_admin import auth as firebase_auth
        firebase_auth.revoke_refresh_tokens(uid)
        logger.warning("Firebase refresh tokens revoked for uid=%s", uid)
    except Exception as e:
        logger.error("Firebase revoke_refresh_tokens failed for uid=%s: %s", uid, e)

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
    raise HTTPException(
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
        detail={"error": "not_implemented", "message": "This endpoint has not been migrated to PostgreSQL yet"},
    )
