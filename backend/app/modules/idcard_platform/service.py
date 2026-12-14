"""Platform ID Card governance service.

Every function is @platform_level: it runs with NO TenantContext and must never
read tenant card, student, RFID or attendance records. Only platform
configuration/access metadata is visible here, and every mutation is audited.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.authorization import AuthContext
from app.core.tenancy.context import platform_level
from app.core.tenancy.repository import guard_fetch_or_none, scope_select
from app.models.idcard_platform import (
    IdcardConfigurationAudit,
    IdcardInstitutionTemplate,
    IdcardPlatformAdminRole,
    IdcardTemplateBlueprint,
    IdcardTemplateVersion,
)
from app.models.institution_module import InstitutionModule
from app.models.platform_admin import PlatformAdmin

SCOPE = "idcard"


def require_super_admin(ctx: AuthContext) -> None:
    """Only an authenticated platform operator may reach this surface."""
    if getattr(ctx, "role", "") != "super_admin" or ctx.institution_id:
        raise HTTPException(status_code=403, detail={"error_code": "PLATFORM_REQUIRED"})


@platform_level
async def active_role(
    session: AsyncSession, platform_admin_id: str
) -> IdcardPlatformAdminRole | None:
    return (
        await session.execute(
            select(IdcardPlatformAdminRole).where(
                IdcardPlatformAdminRole.platform_admin_id == platform_admin_id,
                IdcardPlatformAdminRole.scope == SCOPE,
                IdcardPlatformAdminRole.status == "ACTIVE",
            )
        )
    ).scalar_one_or_none()


@platform_level
async def require_idcard_platform_admin(
    session: AsyncSession, ctx: AuthContext
) -> AuthContext:
    """Platform identity + dedicated ID Card platform authority."""
    require_super_admin(ctx)
    if await active_role(session, ctx.user_id) is None:
        raise HTTPException(
            status_code=403, detail={"error_code": "ID_CARD_PLATFORM_REQUIRED"}
        )
    return ctx


@platform_level
async def bootstrap_platform_admin(
    session: AsyncSession, *, ctx: AuthContext, reason: str
) -> dict[str, Any]:
    """Explicit one-time grant for a Super Admin created after migration 0060.

    Guarded only by Super Admin identity (not the dedicated role), so it breaks
    the /admins deadlock without silently granting authority on every request.
    Idempotent and audited.
    """
    require_super_admin(ctx)
    role = await active_role(session, ctx.user_id)
    if role is not None:
        return {"platform_admin_id": ctx.user_id, "scope": SCOPE, "status": role.status, "already_granted": True}
    from sqlalchemy import select
    role = (
        await session.execute(
            select(IdcardPlatformAdminRole).where(
                IdcardPlatformAdminRole.platform_admin_id == ctx.user_id,
                IdcardPlatformAdminRole.scope == SCOPE,
            )
        )
    ).scalar_one_or_none()
    if role is not None:
        role.status = "ACTIVE"
        role.updated_at = datetime.now(UTC)
        await session.commit()
        return {"platform_admin_id": ctx.user_id, "scope": SCOPE, "status": "ACTIVE", "already_granted": True}
    role = IdcardPlatformAdminRole(
        id=f"ipar_{uuid.uuid4().hex[:24]}",
        platform_admin_id=ctx.user_id,
        scope=SCOPE,
        status="ACTIVE",
        granted_by="bootstrap:super_admin",
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    session.add(role)
    await record_audit(
        session,
        ctx=ctx,
        action="ID_CARD_PLATFORM_ADMIN_GRANTED",
        target_type="platform_admin",
        target_id=ctx.user_id,
        detail={"scope": SCOPE, "bootstrap": True, "reason": reason},
    )
    await session.commit()
    return {"platform_admin_id": ctx.user_id, "scope": SCOPE, "status": "ACTIVE", "already_granted": False}


@platform_level
async def record_audit(
    session: AsyncSession,
    *,
    ctx: AuthContext,
    action: str,
    target_type: str,
    target_id: str | None = None,
    detail: dict[str, Any] | None = None,
    reason: str | None = None,
) -> IdcardConfigurationAudit:
    payload = detail or {}
    row = IdcardConfigurationAudit(
        id=f"ica_{uuid.uuid4().hex[:24]}",
        actor_id=ctx.user_id,
        actor_email=ctx.email,
        action=action,
        target_type=target_type,
        target_id=target_id,
        reason=reason or payload.get("reason"),
        detail=payload,
        created_at=datetime.now(UTC),
    )
    session.add(row)
    await session.flush()
    return row


@platform_level
async def dashboard(session: AsyncSession) -> dict[str, Any]:
    """Aggregates from platform access metadata only — never tenant records."""
    total = await session.scalar(
        select(func.count())
        .select_from(InstitutionModule)
        .where(InstitutionModule.module_code == "id_cards")
    )
    enabled = await session.scalar(
        select(func.count())
        .select_from(InstitutionModule)
        .where(
            InstitutionModule.module_code == "id_cards",
            InstitutionModule.enabled.is_(True),
        )
    )
    admins = await session.scalar(
        select(func.count())
        .select_from(IdcardPlatformAdminRole)
        .where(
            IdcardPlatformAdminRole.scope == SCOPE,
            IdcardPlatformAdminRole.status == "ACTIVE",
        )
    )
    recent = (
        await session.execute(
            select(IdcardConfigurationAudit)
            .order_by(IdcardConfigurationAudit.created_at.desc())
            .limit(10)
        )
    ).scalars().all()
    return {
        "institutions_using_id_cards": int(total or 0),
        "active_institutions": int(enabled or 0),
        "disabled_institutions": int((total or 0) - (enabled or 0)),
        "active_platform_admins": int(admins or 0),
        "recent_changes": [
            {
                "id": row.id,
                "actor_id": row.actor_id,
                "actor_email": row.actor_email,
                "action": row.action,
                "target_type": row.target_type,
                "target_id": row.target_id,
                "detail": row.detail or {},
                "created_at": row.created_at,
            }
            for row in recent
        ],
    }


@platform_level
async def list_admin_roles(session: AsyncSession) -> list[dict[str, Any]]:
    rows = (
        await session.execute(
            select(IdcardPlatformAdminRole, PlatformAdmin)
            .join(PlatformAdmin, PlatformAdmin.id == IdcardPlatformAdminRole.platform_admin_id)
            .where(IdcardPlatformAdminRole.scope == SCOPE)
            .order_by(PlatformAdmin.email)
        )
    ).all()
    return [
        {
            "id": role.id,
            "platform_admin_id": role.platform_admin_id,
            "platform_admin_email": admin.email,
            "platform_admin_name": admin.name,
            "scope": role.scope,
            "status": role.status,
            "granted_by": role.granted_by,
            "created_at": role.created_at,
            "updated_at": role.updated_at,
        }
        for role, admin in rows
    ]


@platform_level
async def grant_admin_role(
    session: AsyncSession, *, ctx: AuthContext, platform_admin_id: str
) -> dict[str, Any]:
    admin = await session.get(PlatformAdmin, platform_admin_id)
    if admin is None or admin.status != "active":
        raise HTTPException(status_code=404, detail={"error_code": "PLATFORM_ADMIN_NOT_FOUND"})
    role = (
        await session.execute(
            select(IdcardPlatformAdminRole).where(
                IdcardPlatformAdminRole.platform_admin_id == platform_admin_id,
                IdcardPlatformAdminRole.scope == SCOPE,
            )
        )
    ).scalar_one_or_none()
    if role is None:
        role = IdcardPlatformAdminRole(
            id=f"ipar_{uuid.uuid4().hex[:24]}",
            platform_admin_id=platform_admin_id,
            scope=SCOPE,
            status="ACTIVE",
            granted_by=ctx.user_id,
            created_at=datetime.now(UTC),
            updated_at=datetime.now(UTC),
        )
        session.add(role)
    else:
        role.status = "ACTIVE"
        role.granted_by = ctx.user_id
        role.updated_at = datetime.now(UTC)
    await record_audit(
        session,
        ctx=ctx,
        action="ID_CARD_PLATFORM_ADMIN_GRANTED",
        target_type="platform_admin",
        target_id=platform_admin_id,
        detail={"scope": SCOPE},
    )
    await session.flush()
    return {
        "id": role.id,
        "platform_admin_id": role.platform_admin_id,
        "platform_admin_email": admin.email,
        "platform_admin_name": admin.name,
        "scope": role.scope,
        "status": role.status,
        "granted_by": role.granted_by,
        "created_at": role.created_at,
        "updated_at": role.updated_at,
    }


@platform_level
async def revoke_admin_role(
    session: AsyncSession, *, ctx: AuthContext, role_id: str
) -> dict[str, Any]:
    role = await session.get(IdcardPlatformAdminRole, role_id)
    if role is None or role.scope != SCOPE:
        raise HTTPException(status_code=404, detail={"error_code": "ADMIN_ROLE_NOT_FOUND"})
    role.status = "REVOKED"
    role.updated_at = datetime.now(UTC)
    await record_audit(
        session,
        ctx=ctx,
        action="ID_CARD_PLATFORM_ADMIN_REVOKED",
        target_type="idcard_platform_admin_role",
        target_id=role_id,
        detail={"platform_admin_id": role.platform_admin_id},
    )
    await session.flush()
    return {
        "id": role.id,
        "platform_admin_id": role.platform_admin_id,
        "scope": role.scope,
        "status": role.status,
        "granted_by": role.granted_by,
        "created_at": role.created_at,
        "updated_at": role.updated_at,
    }


@platform_level
async def list_audit(session: AsyncSession, limit: int = 50) -> list[dict[str, Any]]:
    rows = (
        await session.execute(
            select(IdcardConfigurationAudit)
            .order_by(IdcardConfigurationAudit.created_at.desc())
            .limit(min(max(limit, 1), 200))
        )
    ).scalars().all()
    return [
        {
            "id": row.id,
            "actor_id": row.actor_id,
            "actor_email": row.actor_email,
            "action": row.action,
            "target_type": row.target_type,
            "target_id": row.target_id,
            "reason": row.reason,
            "detail": row.detail or {},
            "created_at": row.created_at,
        }
        for row in rows
    ]


@platform_level
async def _snapshot(payload: Any) -> dict[str, Any]:
    return {
        "template_code": payload.template_code,
        "name": payload.name,
        "audience": payload.audience.strip().lower(),
        "orientation": payload.orientation,
        "front_layout": payload.front_layout,
        "back_layout": payload.back_layout,
        "palette": payload.palette,
        "field_layout": payload.field_layout,
        "animation_preset": payload.animation_preset,
        "design": payload.design or {},
    }


@platform_level
async def create_blueprint(
    session: AsyncSession, *, ctx: AuthContext, payload: Any
) -> dict[str, Any]:
    existing = await session.scalar(
        select(IdcardTemplateBlueprint).where(  # audit-exempt: platform-owned blueprint catalog; unique-code check on @platform_level route
            IdcardTemplateBlueprint.template_code == payload.template_code
        )
    )
    if existing is not None:
        raise HTTPException(status_code=409, detail={"error_code": "BLUEPRINT_CODE_EXISTS"})
    blueprint = IdcardTemplateBlueprint(
        id=f"bp_{uuid.uuid4().hex[:24]}",
        template_code=payload.template_code,
        name=payload.name,
        audience=payload.audience.strip().lower(),
        orientation=payload.orientation,
        description=payload.description,
        status="DRAFT",
        created_by=ctx.user_id,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    session.add(blueprint)
    await session.flush()
    version = IdcardTemplateVersion(
        id=f"bpv_{uuid.uuid4().hex[:24]}",
        blueprint_id=blueprint.id,
        version=1,
        snapshot=await _snapshot(payload),
        status="DRAFT",
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    session.add(version)
    await record_audit(
        session,
        ctx=ctx,
        action="ID_CARD_BLUEPRINT_CREATED",
        target_type="idcard_template_blueprint",
        target_id=blueprint.id,
        detail={"template_code": blueprint.template_code},
    )
    await session.flush()
    return {**_blueprint_view(blueprint, 1)}


@platform_level
async def list_blueprints(session: AsyncSession) -> list[dict[str, Any]]:
    # audit-exempt: platform-owned blueprint catalog listing; @platform_level console route
    rows = (await session.execute(
        select(IdcardTemplateBlueprint).order_by(IdcardTemplateBlueprint.template_code)  # audit-exempt: platform-owned blueprint catalog listing; @platform_level console route
    )).scalars().all()
    result = []
    for blueprint in rows:
        latest = await session.scalar(
            select(func.max(IdcardTemplateVersion.version)).where(
                IdcardTemplateVersion.blueprint_id == blueprint.id
            )
        )
        result.append(_blueprint_view(blueprint, int(latest or 0)))
    return result


def _blueprint_view(blueprint: IdcardTemplateBlueprint, latest: int) -> dict[str, Any]:
    return {
        "id": blueprint.id,
        "template_code": blueprint.template_code,
        "name": blueprint.name,
        "audience": blueprint.audience,
        "orientation": blueprint.orientation,
        "description": blueprint.description,
        "status": blueprint.status,
        "latest_version": latest,
        "created_by": blueprint.created_by,
        "created_at": blueprint.created_at,
        "updated_at": blueprint.updated_at,
    }


def _version_view(version: IdcardTemplateVersion) -> dict[str, Any]:
    return {
        "id": version.id,
        "blueprint_id": version.blueprint_id,
        "version": version.version,
        "status": version.status,
        "snapshot": version.snapshot or {},
        "published_at": version.published_at,
        "published_by": version.published_by,
        "created_at": version.created_at,
    }


@platform_level
async def get_blueprint(session: AsyncSession, blueprint_id: str) -> dict[str, Any]:
    blueprint = await guard_fetch_or_none(session.get(IdcardTemplateBlueprint, blueprint_id))
    if blueprint is None:
        raise HTTPException(status_code=404, detail={"error_code": "BLUEPRINT_NOT_FOUND"})
    versions = (
        await session.execute(
            select(IdcardTemplateVersion)
            .where(IdcardTemplateVersion.blueprint_id == blueprint_id)
            .order_by(IdcardTemplateVersion.version.desc())
        )
    ).scalars().all()
    return {
        **_blueprint_view(blueprint, int(versions[0].version) if versions else 0),
        "versions": [_version_view(version) for version in versions],
    }


@platform_level
async def update_blueprint(
    session: AsyncSession, *, ctx: AuthContext, blueprint_id: str, payload: Any
) -> dict[str, Any]:
    blueprint = await guard_fetch_or_none(session.get(IdcardTemplateBlueprint, blueprint_id))
    if blueprint is None:
        raise HTTPException(status_code=404, detail={"error_code": "BLUEPRINT_NOT_FOUND"})
    if blueprint.status == "ARCHIVED":
        raise HTTPException(status_code=409, detail={"error_code": "BLUEPRINT_ARCHIVED"})
    versions = (
        await session.execute(
            select(IdcardTemplateVersion)
            .where(IdcardTemplateVersion.blueprint_id == blueprint_id)
            .order_by(IdcardTemplateVersion.version.desc())
        )
    ).scalars().all()
    snapshot = await _snapshot(payload)
    if versions and versions[0].status == "PUBLISHED":
        # Future edits create a new draft; the published snapshot is immutable.
        version = IdcardTemplateVersion(
            id=f"bpv_{uuid.uuid4().hex[:24]}",
            blueprint_id=blueprint_id,
            version=int(versions[0].version) + 1,
            snapshot=snapshot,
            status="DRAFT",
            created_at=datetime.now(UTC),
            updated_at=datetime.now(UTC),
        )
        session.add(version)
    elif versions:
        versions[0].snapshot = snapshot
        versions[0].updated_at = datetime.now(UTC)
    else:
        raise HTTPException(status_code=409, detail={"error_code": "BLUEPRINT_VERSION_MISSING"})
    for field in ("name", "audience", "orientation", "description"):
        setattr(blueprint, field, getattr(payload, field))
    blueprint.updated_at = datetime.now(UTC)
    await record_audit(
        session,
        ctx=ctx,
        action="ID_CARD_BLUEPRINT_UPDATED",
        target_type="idcard_template_blueprint",
        target_id=blueprint_id,
        detail={"template_code": blueprint.template_code},
    )
    await session.flush()
    return await get_blueprint(session, blueprint_id)


@platform_level
async def publish_version(
    session: AsyncSession, *, ctx: AuthContext, blueprint_id: str
) -> dict[str, Any]:
    blueprint = await guard_fetch_or_none(session.get(IdcardTemplateBlueprint, blueprint_id))
    if blueprint is None:
        raise HTTPException(status_code=404, detail={"error_code": "BLUEPRINT_NOT_FOUND"})
    if blueprint.status == "ARCHIVED":
        raise HTTPException(status_code=409, detail={"error_code": "BLUEPRINT_ARCHIVED"})
    version = (
        await session.execute(
            select(IdcardTemplateVersion)
            .where(
                IdcardTemplateVersion.blueprint_id == blueprint_id,
                IdcardTemplateVersion.status == "DRAFT",
            )
            .order_by(IdcardTemplateVersion.version.desc())
        )
    ).scalars().first()
    if version is None:
        raise HTTPException(status_code=409, detail={"error_code": "NO_DRAFT_VERSION"})
    version.status = "PUBLISHED"
    version.published_at = datetime.now(UTC)
    version.published_by = ctx.user_id
    version.updated_at = datetime.now(UTC)
    blueprint.status = "PUBLISHED"
    blueprint.updated_at = datetime.now(UTC)
    await record_audit(
        session,
        ctx=ctx,
        action="ID_CARD_TEMPLATE_VERSION_PUBLISHED",
        target_type="idcard_template_version",
        target_id=version.id,
        detail={"blueprint_id": blueprint_id, "version": version.version},
    )
    await session.flush()
    return _version_view(version)


@platform_level
async def archive_blueprint(
    session: AsyncSession, *, ctx: AuthContext, blueprint_id: str
) -> dict[str, Any]:
    blueprint = await guard_fetch_or_none(session.get(IdcardTemplateBlueprint, blueprint_id))
    if blueprint is None:
        raise HTTPException(status_code=404, detail={"error_code": "BLUEPRINT_NOT_FOUND"})
    blueprint.status = "ARCHIVED"
    blueprint.updated_at = datetime.now(UTC)
    drafts = (
        await session.execute(
            select(IdcardTemplateVersion).where(
                IdcardTemplateVersion.blueprint_id == blueprint_id,
                IdcardTemplateVersion.status == "DRAFT",
            )
        )
    ).scalars().all()
    for version in drafts:
        version.status = "ARCHIVED"
        version.updated_at = datetime.now(UTC)
    await record_audit(
        session,
        ctx=ctx,
        action="ID_CARD_BLUEPRINT_ARCHIVED",
        target_type="idcard_template_blueprint",
        target_id=blueprint_id,
        detail={"template_code": blueprint.template_code},
    )
    await session.flush()
    return await get_blueprint(session, blueprint_id)


@platform_level
async def unarchive_blueprint(
    session: AsyncSession, *, ctx: AuthContext, blueprint_id: str
) -> dict[str, Any]:
    """Restore an archived blueprint so it can be edited/published again.

    Returns to PUBLISHED when a published version exists (institutions can
    select it again); otherwise returns to DRAFT. The most recent archived
    version is revived as an editable DRAFT so the designer can continue.
    """
    blueprint = await guard_fetch_or_none(session.get(IdcardTemplateBlueprint, blueprint_id))
    if blueprint is None:
        raise HTTPException(status_code=404, detail={"error_code": "BLUEPRINT_NOT_FOUND"})
    if blueprint.status != "ARCHIVED":
        raise HTTPException(status_code=409, detail={"error_code": "BLUEPRINT_NOT_ARCHIVED"})
    versions = (
        await session.execute(
            select(IdcardTemplateVersion)
            .where(IdcardTemplateVersion.blueprint_id == blueprint_id)
            .order_by(IdcardTemplateVersion.version.desc())
        )
    ).scalars().all()
    has_published = any(version.status == "PUBLISHED" for version in versions)
    # Revive the newest archived version as a draft so the designer stays editable.
    for version in versions:
        if version.status == "ARCHIVED":
            version.status = "DRAFT"
            version.updated_at = datetime.now(UTC)
            break
    blueprint.status = "PUBLISHED" if has_published else "DRAFT"
    blueprint.updated_at = datetime.now(UTC)
    await record_audit(
        session,
        ctx=ctx,
        action="ID_CARD_BLUEPRINT_UNARCHIVED",
        target_type="idcard_template_blueprint",
        target_id=blueprint_id,
        detail={
            "template_code": blueprint.template_code,
            "restored_status": blueprint.status,
        },
    )
    await session.flush()
    return await get_blueprint(session, blueprint_id)


@platform_level
async def list_published_versions(session: AsyncSession) -> list[dict[str, Any]]:
    rows = (
        await session.execute(
            select(  # audit-exempt: platform-wide published-version listing; @platform_level console route
                IdcardTemplateVersion, IdcardTemplateBlueprint
            )
            .join(IdcardTemplateBlueprint, IdcardTemplateBlueprint.id == IdcardTemplateVersion.blueprint_id)
            .where(
                IdcardTemplateVersion.status == "PUBLISHED",
                IdcardTemplateBlueprint.status != "ARCHIVED",
            )
            .order_by(IdcardTemplateBlueprint.template_code, IdcardTemplateVersion.version.desc())
        )
    ).all()
    result = []
    for version, blueprint in rows:
        snapshot = version.snapshot or {}
        result.append(
            {
                "version_id": version.id,
                "blueprint_id": blueprint.id,
                "template_code": blueprint.template_code,
                "name": blueprint.name,
                "audience": blueprint.audience,
                "orientation": blueprint.orientation,
                "version": version.version,
                "snapshot": snapshot,
            }
        )
    return result


async def select_published_version(
    session: AsyncSession, *, institution_id: str, version_id: str, actor: str | None
) -> dict[str, Any]:
    """Institution-side selection of a published version. Existing pins never move."""
    version = await session.get(IdcardTemplateVersion, version_id)
    if version is None:
        raise HTTPException(status_code=404, detail={"error_code": "TEMPLATE_VERSION_NOT_FOUND"})
    blueprint = await guard_fetch_or_none(session.get(IdcardTemplateBlueprint, version.blueprint_id))
    if blueprint is None or version.status != "PUBLISHED" or blueprint.status == "ARCHIVED":
        raise HTTPException(status_code=404, detail={"error_code": "TEMPLATE_VERSION_UNAVAILABLE"})

    existing = (
        await session.execute(
            select(IdcardInstitutionTemplate).where(
                IdcardInstitutionTemplate.institution_id == institution_id,
                IdcardInstitutionTemplate.blueprint_version_id == version_id,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        return _assignment_view(existing)

    # Materialise a tenant template from the immutable snapshot. A distinct
    # code avoids overwriting institution-owned designs; existing cards and
    # templates remain untouched.
    from app.modules.id_cards.config import IdCardConfig
    from app.modules.id_cards.engine import IdentityCardEngine
    from app.modules.id_cards.schemas import TemplateCreate
    from app.modules.id_cards.service import get_config

    snapshot = version.snapshot or {}
    code = f"BP-{blueprint.template_code}-v{version.version}"[:50]
    payload = TemplateCreate(
        code=code,
        name=f"{blueprint.name} (v{version.version})"[:120],
        audience=str(snapshot.get("audience") or blueprint.audience),
        palette=snapshot.get("palette") or {},
        field_layout=snapshot.get("field_layout") or [],
        animation_preset=snapshot.get("animation_preset"),
        design=snapshot.get("design") or None,
        enabled=True,
    )
    config = await get_config(session, institution_id)
    tenant_template = await IdentityCardEngine.create_template(session, institution_id, payload, config)
    assignment = IdcardInstitutionTemplate(
        institution_id=institution_id,
        blueprint_version_id=version_id,
        tenant_template_id=tenant_template.id,
        status="ACTIVE",
        selected_by=actor,
        selected_at=datetime.now(UTC),
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    session.add(assignment)
    await session.flush()
    return _assignment_view(assignment)


def _assignment_view(assignment: IdcardInstitutionTemplate) -> dict[str, Any]:
    return {
        "id": assignment.id,
        "institution_id": assignment.institution_id,
        "blueprint_version_id": assignment.blueprint_version_id,
        "tenant_template_id": assignment.tenant_template_id,
        "status": assignment.status,
        "selected_by": assignment.selected_by,
        "selected_at": assignment.selected_at,
    }


async def list_institution_templates(
    session: AsyncSession, institution_id: str
) -> list[dict[str, Any]]:
    rows = (
        await session.execute(
            select(IdcardInstitutionTemplate)
            .where(IdcardInstitutionTemplate.institution_id == institution_id)
            .order_by(IdcardInstitutionTemplate.selected_at.desc())
        )
    ).scalars().all()
    return [_assignment_view(row) for row in rows]


__all__ = [
    "active_role",
    "archive_blueprint",
    "create_blueprint",
    "dashboard",
    "get_blueprint",
    "grant_admin_role",
    "list_admin_roles",
    "list_audit",
    "list_blueprints",
    "list_institution_templates",
    "list_published_versions",
    "publish_version",
    "record_audit",
    "require_idcard_platform_admin",
    "require_super_admin",
    "revoke_admin_role",
    "select_published_version",
    "update_blueprint",
]
