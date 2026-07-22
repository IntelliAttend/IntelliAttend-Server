"""
V2 Admin Schemas — Administrative Command Center

Three-Axis RBAC Partitioning:
  Axis A — Super Administrator  (infra:write, security:override, sys:config)
  Axis B — Security Operations   (security:read, device:unbind, account:suspend)
  Axis C — Academic Operations   (academic:write, report:aggregate, quarantine:resolve)

Every admin request is logged to the admin_audit_log table with full
traceability: timestamp, IP address, user agent, admin token ID, and a
structured diff of the mutation.
"""

from pydantic import BaseModel, Field

# ── Axis A: Infrastructure (Super Administrator) ───────────────────────────


class SystemConfigUpdate(BaseModel):
    """Toggle system-wide infrastructure parameters."""

    play_integrity_required: bool | None = Field(
        None,
        description="When True, failed Play Integrity causes hard rejection vs score penalty",
    )
    gps_geofence_radius_meters: int | None = Field(
        None,
        ge=10,
        le=5000,
        description="Global geofence radius override",
    )
    trust_score_accept_threshold: int | None = Field(
        None,
        ge=0,
        le=100,
        description="Minimum trust score for automatic acceptance",
    )
    force_redis_failover: bool | None = Field(
        None,
        description="When True, forces the system to bypass Redis and use PostgreSQL only",
    )
    maintenance_mode: bool | None = Field(
        None,
        description="When True, scan endpoints return 503 with maintenance message",
    )


class SystemConfigResponse(BaseModel):
    applied: dict = Field(default_factory=dict, description="Keys that were updated")
    config_version: int = 0


class RedisFailoverRequest(BaseModel):
    action: str = Field(..., pattern="^(FAILOVER|RESTORE|STATUS)$")


class SecurityWeightUpdate(BaseModel):
    gate0_weight: int | None = Field(None, ge=0, le=100)
    gate1_weight: int | None = Field(None, ge=0, le=100)
    gate2_weight: int | None = Field(None, ge=0, le=100)
    gate3_weight: int | None = Field(None, ge=0, le=100)
    defcon_level: int | None = Field(None, ge=1, le=5)


# ── Axis B: Security Operations ────────────────────────────────────────────


class DeviceUnbindRequest(BaseModel):
    student_id: str = Field(..., description="Student roll number or Firebase UID")
    reason: str = Field("Authorized device unbinding by security admin")


class AccountSuspendRequest(BaseModel):
    student_id: str
    reason: str = Field("Security violation — suspended by security operations")
    duration_hours: int | None = Field(None, ge=1, le=720, description="Auto-lift after N hours")


class AccountLiftSuspensionRequest(BaseModel):
    student_id: str
    reason: str = Field("Security review completed — suspension lifted")


class ProxyClusterResponse(BaseModel):
    session_id: str
    device_fingerprint: str
    bound_students: list[str] = Field(default_factory=list)
    detected_at_ms: int = 0


class PoisonPillRecord(BaseModel):
    pill_id: str
    student_id: str
    device_id: str
    reason: str
    monotonic_timestamp_ms: int = 0
    received_at_ms: int = 0
    signature_hex: str | None = None


# ── Axis C: Academic Operations ────────────────────────────────────────────


class QuarantinePromoteRequest(BaseModel):
    student_id: str
    session_id: str
    reason: str = Field("Manual override by academic operations")
    promote_to: str = Field(
        "present",
        pattern="^(present|absent)$",
        description="Target status to promote the pending_audit record to",
    )


class ClearFlagRequest(BaseModel):
    student_id: str
    session_id: str
    flag: str = Field(..., description="Flag to dismiss, e.g. STATIONARY_SCAN")
    reason: str = Field("Manual flag dismissal by academic operations")


class AttendanceMarginUpdate(BaseModel):
    department_id: str
    new_margin_percent: float = Field(..., ge=0, le=100, description="Attendance margin percentage")


class CohortAnalyticsResponse(BaseModel):
    department_id: str
    total_students: int = 0
    attendance_mean: float = 0.0
    attendance_median: float = 0.0
    attendance_std: float = 0.0
    at_risk_count: int = 0
    flagged_anomalies: list[dict] = Field(default_factory=list)


# ── Token Revocation ───────────────────────────────────────────────────────


class RevokeUserRequest(BaseModel):
    """Revoke a user's active tokens and optionally blacklist their UID."""

    uid: str = Field(..., description="Firebase UID of the user to revoke")
    reason: str = Field(
        "Administrative revocation — account compromised", description="Reason for revocation"
    )


# ── Admin Audit Log (immutable block) ──────────────────────────────────────


class AdminAuditLogEntry(BaseModel):
    actor_id: str
    actor_axis: str
    action_type: str
    resource: str
    resource_id: str
    details: dict = Field(default_factory=dict)
    ip_address: str = ""
    user_agent: str = ""
    recorded_at_ms: int = 0
