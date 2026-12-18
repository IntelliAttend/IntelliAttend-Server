"""Institution-owned settings, workflow and RFID policy configuration.

Defaults are inherited from platform configuration. Every write is audited in
the tenant-scoped append-only ledger with actor, action, reason and timestamp.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.authorization import AuthContext
from app.core.tenancy.capabilities import PERSONAS
from app.core.tenancy.repository import guard_fetch_or_none, scope_select
from app.models.idcard_platform import (
    IdcardInstitutionAudit,
    IdcardInstitutionSettings,
    IdcardRfidSettings,
    IdcardWorkflowConfig,
    IdcardWorkflowPreset,
)
from app.modules.id_cards.config import IdCardConfig
from app.modules.idcard_platform.features import platform_feature_available
from app.modules.idcard_platform.governance import active_qr_config

DEFAULT_WORKFLOW: dict[str, Any] = {
    "approval_required": True,
    "approver_roles": [],
    "generator_roles": [],
    "issuer_roles": [],
    "replacement_requires_approval": True,
    "customized": False,
}

ALLOWED_ROLES = frozenset(PERSONAS) | frozenset(
    {"student", "faculty", "admin", "principal", "hod", "watchman", "registrar"}
)
_PREFIX = re.compile(r"^[A-Z]{2,6}$")


async def record_audit(
    session: AsyncSession,
    *,
    institution_id: str,
    ctx: AuthContext,
    action: str,
    reason: str,
    detail: dict[str, Any] | None = None,
) -> IdcardInstitutionAudit:
    row = IdcardInstitutionAudit(
        institution_id=institution_id,
        actor_id=ctx.user_id,
        actor_email=getattr(ctx, "email", None),
        action=action,
        reason=reason,
        detail=detail or {},
        created_at=datetime.now(UTC),
    )
    session.add(row)
    await session.flush()
    return row


def _default_qr_settings() -> dict[str, Any]:
    return {"enabled": True, "expiry_seconds": 300, "exposed_fields": ["institution_name", "status"]}


async def get_settings(session: AsyncSession, institution_id: str) -> dict[str, Any]:
    defaults = IdCardConfig()
    qr = _default_qr_settings()
    try:
        platform_qr = (await active_qr_config(session))["config"]
        qr.update(
            {
                "expiry_seconds": int(platform_qr.get("expiry_seconds") or 300),
                "exposed_fields": list(platform_qr.get("exposed_fields") or qr["exposed_fields"]),
            }
        )
    except HTTPException:
        pass
    row = await guard_fetch_or_none(session.get(IdcardInstitutionSettings, institution_id))
    if row is None:
        return {
            "id_code_prefix": defaults.id_code_prefix,
            "enabled_audiences": list(defaults.enabled_audiences),
            "qr_settings": qr,
            "inherited": True,
        }
    return {
        "id_code_prefix": row.id_code_prefix,
        "enabled_audiences": list(row.enabled_audiences or defaults.enabled_audiences),
        "qr_settings": {**qr, **(row.qr_settings or {})},
        "inherited": False,
    }


async def update_settings(
    session: AsyncSession,
    *,
    institution_id: str,
    ctx: AuthContext,
    payload: Any,
) -> dict[str, Any]:
    current = await get_settings(session, institution_id)
    prefix = payload.id_code_prefix or current["id_code_prefix"]
    if not _PREFIX.fullmatch(prefix):
        raise HTTPException(status_code=400, detail={"error_code": "INVALID_PREFIX"})
    audiences = payload.enabled_audiences or current["enabled_audiences"]
    platform_audiences = set(IdCardConfig().enabled_audiences)
    if not audiences or any(item not in platform_audiences for item in audiences):
        raise HTTPException(
            status_code=400,
            detail={"error_code": "AUDIENCE_NOT_ALLOWED", "message": "Audiences must be a platform-approved subset"},
        )
    qr_settings = dict(current["qr_settings"])
    if payload.qr_settings is not None:
        qr_settings.update(payload.qr_settings)
        if qr_settings.get("enabled") and not await platform_feature_available(
            session, institution_id, "qr"
        ):
            raise HTTPException(status_code=403, detail={"error_code": "FEATURE_DISABLED", "feature": "qr"})
        limit = int(current["qr_settings"].get("expiry_seconds") or 300)
        expiry = int(qr_settings.get("expiry_seconds") or limit)
        if expiry > limit:
            raise HTTPException(
                status_code=400,
                detail={"error_code": "QR_EXPIRY_EXCEEDS_PLATFORM_LIMIT", "message": f"Maximum {limit}s"},
            )
        allowed_fields = set(current["qr_settings"].get("exposed_fields") or [])
        if any(field not in allowed_fields for field in (qr_settings.get("exposed_fields") or [])):
            raise HTTPException(status_code=400, detail={"error_code": "QR_FIELDS_NOT_ALLOWED"})
    row = await guard_fetch_or_none(session.get(IdcardInstitutionSettings, institution_id))
    if row is None:
        row = IdcardInstitutionSettings(institution_id=institution_id)
        session.add(row)
    row.id_code_prefix = prefix
    row.enabled_audiences = list(audiences)
    row.qr_settings = qr_settings
    row.updated_at = datetime.now(UTC)
    await record_audit(
        session,
        institution_id=institution_id,
        ctx=ctx,
        action="ID_CARD_SETTINGS_UPDATED",
        reason=payload.reason,
        detail={"id_code_prefix": prefix, "enabled_audiences": audiences},
    )
    await session.flush()
    return {"id_code_prefix": prefix, "enabled_audiences": audiences, "qr_settings": qr_settings, "inherited": False}


async def get_workflow(session: AsyncSession, institution_id: str) -> dict[str, Any]:
    row = await guard_fetch_or_none(session.get(IdcardWorkflowConfig, institution_id))
    if row is None:
        return {**DEFAULT_WORKFLOW, "adopted_preset_id": None, "inherited": True}
    workflow = dict(DEFAULT_WORKFLOW)
    workflow.update(row.workflow or {})
    return {**workflow, "adopted_preset_id": row.adopted_preset_id, "inherited": False}


def _validate_workflow(workflow: dict[str, Any]) -> None:
    for key in ("approver_roles", "generator_roles", "issuer_roles"):
        roles = workflow.get(key) or []
        if not isinstance(roles, list) or any(role not in ALLOWED_ROLES for role in roles):
            raise HTTPException(
                status_code=400,
                detail={"error_code": "INVALID_WORKFLOW_ROLE", "field": key},
            )


async def update_workflow(
    session: AsyncSession, *, institution_id: str, ctx: AuthContext, payload: Any
) -> dict[str, Any]:
    workflow = dict(payload.workflow)
    _validate_workflow(workflow)
    workflow["customized"] = True
    row = await guard_fetch_or_none(session.get(IdcardWorkflowConfig, institution_id))
    if row is None:
        row = IdcardWorkflowConfig(institution_id=institution_id)
        session.add(row)
    row.workflow = workflow
    row.updated_at = datetime.now(UTC)
    await record_audit(
        session,
        institution_id=institution_id,
        ctx=ctx,
        action="ID_CARD_WORKFLOW_UPDATED",
        reason=payload.reason,
        detail={"workflow": workflow},
    )
    await session.flush()
    return {**workflow, "adopted_preset_id": row.adopted_preset_id, "inherited": False}


async def adopt_preset(
    session: AsyncSession, *, institution_id: str, ctx: AuthContext, preset_id: str, reason: str
) -> dict[str, Any]:
    preset = await session.get(IdcardWorkflowPreset, preset_id)
    if preset is None or preset.status != "PUBLISHED":
        raise HTTPException(status_code=404, detail={"error_code": "PRESET_NOT_AVAILABLE"})
    config = dict(preset.config or {})
    workflow = dict(DEFAULT_WORKFLOW)
    # Preset supplies safe defaults; approver roles stay empty until the
    # institution explicitly chooses its responsible people.
    workflow.update(
        {
            "approval_required": bool(config.get("approval_required", True)),
            "replacement_requires_approval": bool(config.get("replacement_requires_approval", True)),
            "customized": False,
        }
    )
    row = await guard_fetch_or_none(session.get(IdcardWorkflowConfig, institution_id))
    if row is None:
        row = IdcardWorkflowConfig(institution_id=institution_id)
        session.add(row)
    row.workflow = workflow
    row.adopted_preset_id = preset_id
    row.updated_at = datetime.now(UTC)
    await record_audit(
        session,
        institution_id=institution_id,
        ctx=ctx,
        action="ID_CARD_WORKFLOW_PRESET_ADOPTED",
        reason=reason,
        detail={"preset_id": preset_id, "code": preset.code, "version": preset.version},
    )
    await session.flush()
    return {**workflow, "adopted_preset_id": preset_id, "inherited": False}


async def get_rfid_settings(session: AsyncSession, institution_id: str) -> dict[str, Any]:
    row = await guard_fetch_or_none(session.get(IdcardRfidSettings, institution_id))
    if row is None:
        return {"rfid_enabled": True, "zone_settings": {}, "inherited": True}
    return {"rfid_enabled": row.rfid_enabled, "zone_settings": row.zone_settings or {}, "inherited": False}


async def update_rfid_settings(
    session: AsyncSession, *, institution_id: str, ctx: AuthContext, payload: Any
) -> dict[str, Any]:
    current = await get_rfid_settings(session, institution_id)
    enabled = current["rfid_enabled"] if payload.rfid_enabled is None else payload.rfid_enabled
    zones = dict(current["zone_settings"])
    if payload.zone_settings is not None:
        for key, value in payload.zone_settings.items():
            if not isinstance(key, str) or not isinstance(value, bool):
                raise HTTPException(status_code=400, detail={"error_code": "INVALID_ZONE_SETTING"})
            zones[key] = value
    if enabled and not await platform_feature_available(session, institution_id, "rfid"):
        raise HTTPException(status_code=403, detail={"error_code": "FEATURE_DISABLED", "feature": "rfid"})
    row = await guard_fetch_or_none(session.get(IdcardRfidSettings, institution_id))
    if row is None:
        row = IdcardRfidSettings(institution_id=institution_id)
        session.add(row)
    row.rfid_enabled = enabled
    row.zone_settings = zones
    row.updated_at = datetime.now(UTC)
    await record_audit(
        session,
        institution_id=institution_id,
        ctx=ctx,
        action="RFID_SETTINGS_UPDATED",
        reason=payload.reason,
        detail={"rfid_enabled": enabled, "zone_settings": zones},
    )
    await session.flush()
    return {"rfid_enabled": enabled, "zone_settings": zones, "inherited": False}


async def zone_enabled(
    session: AsyncSession, institution_id: str, zone_code: str, zone_type: str
) -> bool:
    settings = await get_rfid_settings(session, institution_id)
    zones = settings["zone_settings"]
    for key in (zone_code, zone_code.upper(), zone_type, zone_type.upper()):
        if key in zones:
            return bool(zones[key])
    return True


async def list_audit(
    session: AsyncSession, institution_id: str, limit: int = 50
) -> list[dict[str, Any]]:
    rows = (
        await session.execute(
            select(IdcardInstitutionAudit)
            .where(IdcardInstitutionAudit.institution_id == institution_id)
            .order_by(IdcardInstitutionAudit.created_at.desc())
            .limit(min(max(limit, 1), 200))
        )
    ).scalars().all()
    return [
        {
            "id": row.id,
            "actor_id": row.actor_id,
            "actor_email": row.actor_email,
            "action": row.action,
            "reason": row.reason,
            "detail": row.detail or {},
            "created_at": row.created_at,
        }
        for row in rows
    ]


__all__ = [
    "adopt_preset", "get_rfid_settings", "get_settings", "get_workflow",
    "list_audit", "record_audit", "update_rfid_settings", "update_settings",
    "update_workflow", "zone_enabled",
]
