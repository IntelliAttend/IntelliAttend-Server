"""Scoped API tokens for integrations and automations.

A token is an actor with a role set and an org scope, issued by the super
admin. Only its SHA-256 hash is stored; the plaintext is returned once.
"""

from __future__ import annotations

import hashlib
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.tenancy.context import tenant_scope
from app.models.institution_module import InstitutionModule
from app.models.tenant_api_token import TenantApiToken
from app.modules.platform.service import record_audit

TOKEN_PREFIX = "ita_"


def _hash(plaintext: str) -> str:
    return hashlib.sha256(plaintext.encode("utf-8")).hexdigest()


async def create_token(
    session: AsyncSession, *, institution_id: str, name: str,
    role_keys: list[str], scope_type: str | None, scope_id: str | None,
    expires_days: int | None, actor_id: str, actor_email: str | None,
) -> dict[str, Any]:
    from app.models.institution_role import InstitutionRole

    if not name or not name.strip():
        raise HTTPException(status_code=400, detail={"error_code": "NAME_REQUIRED"})
    if not role_keys:
        raise HTTPException(status_code=400, detail={"error_code": "ROLE_REQUIRED"})
    if scope_type not in (None, "department", "section", "program", "campus"):
        raise HTTPException(status_code=400, detail={"error_code": "INVALID_SCOPE_TYPE"})
    with tenant_scope(institution_id, role="super_admin", status="platform"):
        for key in role_keys:
            role = await session.get(InstitutionRole, (institution_id, key))
            if role is None or not role.is_active:
                raise HTTPException(status_code=404, detail={"error_code": "ROLE_NOT_FOUND", "role_key": key})
        plaintext = TOKEN_PREFIX + secrets.token_urlsafe(36)
        row = TenantApiToken(
            id=f"tok_{uuid.uuid4().hex[:20]}",
            institution_id=institution_id,
            name=name.strip(),
            token_prefix=plaintext[:16],
            token_hash=_hash(plaintext),
            role_keys=list(role_keys),
            scope_type=scope_type,
            scope_id=scope_id,
            created_by=actor_id,
            expires_at=datetime.now(UTC) + timedelta(days=expires_days)
            if expires_days else None,
        )
        session.add(row)
        await record_audit(
            session, actor_id=actor_id, actor_email=actor_email,
            institution_id=institution_id, action="API_TOKEN_CREATED",
            detail={"token_id": row.id, "name": row.name, "role_keys": role_keys,
                    "scope_type": scope_type, "scope_id": scope_id},
        )
        await session.commit()
    return {
        "token_id": row.id, "name": row.name, "token": plaintext,
        "expires_at": row.expires_at.isoformat() if row.expires_at else None,
    }


async def list_tokens(session: AsyncSession, institution_id: str) -> list[dict[str, Any]]:
    rows = (
        await session.execute(
            select(TenantApiToken).where(
                TenantApiToken.institution_id == institution_id
            ).order_by(TenantApiToken.created_at.desc())
        )
    ).scalars().all()
    return [
        {
            "token_id": r.id, "name": r.name, "token_prefix": r.token_prefix,
            "role_keys": r.role_keys, "scope_type": r.scope_type, "scope_id": r.scope_id,
            "created_at": r.created_at.isoformat() if r.created_at else None,
            "expires_at": r.expires_at.isoformat() if r.expires_at else None,
            "last_used_at": r.last_used_at.isoformat() if r.last_used_at else None,
            "revoked": bool(r.revoked_at),
        }
        for r in rows
    ]


async def revoke_token(
    session: AsyncSession, *, institution_id: str, token_id: str,
    actor_id: str, actor_email: str | None,
) -> dict[str, Any]:
    with tenant_scope(institution_id, role="super_admin", status="platform"):
        row = await session.get(TenantApiToken, token_id)
        if row is None or row.institution_id != institution_id:
            raise HTTPException(status_code=404, detail={"error_code": "TOKEN_NOT_FOUND"})
        row.revoked_at = datetime.now(UTC)
        await record_audit(
            session, actor_id=actor_id, actor_email=actor_email,
            institution_id=institution_id, action="API_TOKEN_REVOKED",
            detail={"token_id": token_id, "name": row.name},
        )
        await session.commit()
    return {"token_id": token_id, "revoked": True}


async def resolve_token_access(
    session: AsyncSession, plaintext: str
) -> dict[str, Any] | None:
    """Resolve a token into permissions, scope and axis. Never returns secrets."""
    if not plaintext.startswith(TOKEN_PREFIX):
        return None
    digest = _hash(plaintext)
    with tenant_scope("__token_lookup__", role="super_admin", status="platform"):
        row = (
            await session.execute(
                select(TenantApiToken).where(
                    TenantApiToken.token_hash == digest,
                    TenantApiToken.revoked_at.is_(None),
                )
            )
        ).scalar_one_or_none()
    if row is None:
        return None
    if row.expires_at is not None and row.expires_at <= datetime.now(UTC):
        return None

    from app.core.tenancy.access import (
        _load_capability_denies,
        _load_role_definitions,
        apply_capability_denies,
        module_ceiling,
    )
    from app.models.role_capability_override import RoleCapabilityOverride

    institution_id = row.institution_id
    module_rows = (
        await session.execute(
            select(InstitutionModule.module_code, InstitutionModule.enabled, InstitutionModule.expires_at)
            .where(InstitutionModule.institution_id == institution_id)
        )
    ).all()
    from app.core.tenancy.entitlements import effective_modules

    modules = effective_modules([(c, bool(e), x) for c, e, x in module_rows], now=datetime.now(UTC))
    ceiling = module_ceiling(frozenset(str(m) for m in modules))
    definitions = await _load_role_definitions(session, institution_id, set(row.role_keys))
    granted: set[str] = set()
    withheld: set[str] = set()
    axes: set[str] = set()
    use_static_floor = True
    scope_class = "institution"
    for key in row.role_keys:
        definition = definitions.get(key)
        if definition is None:
            continue
        use_static_floor = use_static_floor and definition["use_static_floor"]
        if definition["axis"]:
            axes.add(definition["axis"])
        scope_class = definition["scope_class"]
        for permission, allowed in definition["permissions"].items():
            if not allowed:
                withheld.add(permission)
            elif permission in ceiling:
                granted.add(permission)
    if use_static_floor:
        from app.core.rbac.policies import get_role_permissions

        static = {p.value for p in get_role_permissions(row.role_keys[0])} & ceiling
        granted |= static - withheld
    for persona_code in (row.role_keys[0],):
        denies = await _load_capability_denies(session, institution_id, persona_code)
        granted = set(apply_capability_denies(frozenset(granted), denies))
    role_denies = (
        await session.execute(
            select(RoleCapabilityOverride.capability).where(
                RoleCapabilityOverride.institution_id == institution_id,
                RoleCapabilityOverride.role_key.in_(row.role_keys),
                RoleCapabilityOverride.allowed.is_(False),
            )
        )
    ).scalars().all()
    if role_denies:
        granted = set(apply_capability_denies(frozenset(granted), set(role_denies)))

    with tenant_scope(institution_id, role="super_admin", status="platform"):
        row.last_used_at = datetime.now(UTC)
        await session.commit()

    return {
        "institution_id": institution_id,
        "token_id": row.id,
        "permissions": sorted(granted - withheld),
        "axis": sorted(axes)[0] if axes else None,
        "scope_class": scope_class,
        "scope_type": row.scope_type,
        "scope_id": row.scope_id,
        "modules": frozenset(str(m) for m in modules),
    }
