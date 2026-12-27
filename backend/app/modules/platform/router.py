from dataclasses import asdict

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import select

from app.core.authorization import AuthContext, authorize
from app.core.config import settings
from app.core.database import get_session_factory
from app.core.time import utc_now
from app.models.tenant_handover import TenantHandover
from app.models.tenant_onboarding_record import TenantOnboardingRecord
from app.modules.platform import organization_service as org_service
from app.modules.platform import service
from app.modules.platform.lifecycle import router as lifecycle_router
from app.modules.platform.schemas import (
    ApplyScopePresetRequest,
    AssignBoardRoomRequest,
    AssignRoleRequest,
    AssignScopeBundleRequest,
    AutomationEnabledRequest,
    AutomationTestRequest,
    CloseSupportRequest,
    CreateInstitutionRequest,
    CreateTokenRequest,
    FirmwareRolloutRequest,
    GroupMemberRequest,
    GroupRoleRequest,
    HandoverRequest,
    IssueBoardCommandRequest,
    LinkScopeNodeResourceRequest,
    OpenSupportRequest,
    OperatorActionRequest,
    PreviewSetupRequest,
    ProvisionOperatorRequest,
    PublishOnboardingRequest,
    PublishSetupRequest,
    RevokeClientRequest,
    RoleActionRequest,
    RoleCapabilitiesRequest,
    RotateClientRequest,
    SaveGroupRequest,
    SavePlanRequest,
    SaveRoleBundleRequest,
    SaveRoleRequest,
    SaveSetupDraftRequest,
    SetBoardStatusRequest,
    SetCapabilityRequest,
    SetCapabilityTemplateRequest,
    SetClientRequest,
    SetClientScopesRequest,
    SetDomainRequest,
    SetFunctionRequest,
    SetModuleRequest,
    SetModuleSeatRequest,
    SetPersonaPresenceRequest,
    SetStatusRequest,
    TokenActionRequest,
    TransferAssignmentRequest,
    UpdateProfileRequest,
    ValidateGatesRequest,
)
from app.services.onboarding.gate_validator import validate_all_gates
from app.services.onboarding.onboarding_service import (
    GatesNotClearedError,
    HandoverCredentialError,
    OnboardingNotLockedError,
    OnboardingServiceError,
    handover_onboarding,
    publish_onboarding,
)
from app.services.storage.artifact_service import ArtifactService, ArtifactServiceError

router = APIRouter(tags=["Platform"])

# The tenant lifecycle routes live in their own module but belong to the
# platform surface, so they are mounted here rather than in main.py.
router.include_router(lifecycle_router)


def _actor(ctx: AuthContext) -> tuple[str, str | None]:
    return ctx.user_id, getattr(ctx, "email", None)


@router.get("/api/v1/platform/me")
async def platform_me(ctx: AuthContext = Depends(authorize())):
    """Identity projection for platform operators (the panel needs the role)."""
    service.require_super_admin(ctx)
    return {
        "role": "super_admin",
        "user_id": ctx.user_id,
        "email": getattr(ctx, "email", None),
        "name": getattr(ctx, "name", None),
    }


@router.post("/api/v1/platform/me/mfa/enroll")
async def enroll_platform_mfa(ctx: AuthContext = Depends(authorize(platform_admin=True))):
    """Record that this platform operator completed second-factor enrolment.

    The second factor itself is verified by the identity provider; this call
    records the outcome so the platform gate can enforce it.
    """
    service.require_super_admin(ctx)
    from app.models.platform_admin import PlatformAdmin

    factory = get_session_factory()
    async with factory() as session:
        row = (
            await session.execute(
                select(PlatformAdmin).where(PlatformAdmin.id == ctx.user_id)
            )
        ).scalar_one_or_none()
        if row is None:
            raise HTTPException(status_code=404, detail={"error_code": "PLATFORM_REQUIRED"})
        row.mfa_enrolled = True
        await service.record_audit(
            session, actor_id=ctx.user_id, actor_email=getattr(ctx, "email", None),
            institution_id=None, action="PLATFORM_MFA_ENROLLED",
            detail={"platform_admin_id": row.id},
        )
        await session.commit()
    return {"mfa_enrolled": True}


@router.get("/api/v1/platform/dashboard")
async def dashboard(ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await service.dashboard(session)


@router.get("/api/v1/platform/catalog")
async def catalog(ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await service.catalog(session)


@router.get("/api/v1/platform/capabilities")
async def capabilities(ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    from app.core.tenancy.capabilities import ALL_CAPABILITIES, CAPABILITY_MODULE

    return {
        "capabilities": sorted(c.value for c in ALL_CAPABILITIES),
        "capability_module": {c.value: mod for c, mod in CAPABILITY_MODULE.items()},
    }


# ── Server infrastructure: Cloudflare R2 (platform operator only) ───────────
# R2 is shared across tenants, so it belongs to the platform console, not to
# a tenant's admin config. All three endpoints are super-admin gated; the
# frontend never receives R2 credentials, only a short-lived presigned URL.


@router.get("/api/v1/platform/storage/r2/status")
async def r2_storage_status(ctx: AuthContext = Depends(authorize())):
    service.require_super_admin(ctx)
    from app.services.storage.r2_client import r2_status

    return await r2_status()


@router.get("/api/v1/platform/storage/r2/objects")
async def r2_storage_objects(
    prefix: str = "",
    max_keys: int = Query(100, ge=1, le=1000),
    continuation_token: str | None = None,
    ctx: AuthContext = Depends(authorize()),
):
    service.require_super_admin(ctx)
    from app.services.storage.r2_client import list_r2_objects

    return await list_r2_objects(
        prefix=prefix, max_keys=max_keys, continuation_token=continuation_token
    )


@router.get("/api/v1/platform/artifacts/usage")
async def artifact_usage(
    institution_id: str | None = None,
    ctx: AuthContext = Depends(authorize()),
):
    """Cross-tenant artifact consumption. Platform read audit is automatic."""
    service.require_super_admin(ctx)
    from sqlalchemy import func

    from app.models.artifact import Artifact

    stmt = select(
        Artifact.institution_id, func.sum(Artifact.size_bytes), func.count(Artifact.id)
    ).where(Artifact.is_active.is_(True))
    if institution_id:
        stmt = stmt.where(Artifact.institution_id == institution_id)
    stmt = stmt.group_by(Artifact.institution_id).order_by(Artifact.institution_id)
    factory = get_session_factory()
    async with factory() as session:
        rows = (await session.execute(stmt)).all()
    return {
        "items": [
            {"institution_id": row[0], "bytes": int(row[1] or 0), "objects": int(row[2] or 0)}
            for row in rows
        ]
    }


@router.get("/api/v1/platform/permissions")
async def permissions_catalog(ctx: AuthContext = Depends(authorize(platform_admin=True))):
    """The full permission vocabulary for the super-admin role builder."""
    service.require_super_admin(ctx)
    from app.core.rbac.permissions import PERMISSION_MODULE, Permission

    by_module: dict[str, list[str]] = {}
    for permission in Permission:
        by_module.setdefault(PERMISSION_MODULE.get(permission, "other"), []).append(permission.value)
    return {"permissions": sorted(p.value for p in Permission), "by_module": by_module}


@router.get("/api/v1/platform/templates")
async def templates(ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    return service.list_templates()


@router.get("/api/v1/platform/institutions")
async def institutions(q: str = "", status: str = "", ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await service.list_institutions(session, q=q, status=status)


@router.get("/api/v1/platform/institutions/{institution_id}")
async def institution(institution_id: str, ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await service.get_institution(session, institution_id)


@router.post("/api/v1/platform/institutions", status_code=201)
async def create_institution(body: CreateInstitutionRequest, ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    actor_id, actor_email = _actor(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await service.create_institution(
            session, name=body.name, slug=body.slug, timezone=body.timezone,
            plan=body.plan, modules=body.modules,
            actor_id=actor_id, actor_email=actor_email,
        )


@router.post("/api/v1/platform/institutions/{institution_id}/modules")
async def set_module(institution_id: str, body: SetModuleRequest, ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    actor_id, actor_email = _actor(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await service.set_module(
            session, institution_id=institution_id, module_code=body.module_code,
            enabled=body.enabled, access_mode=body.access_mode,
            plan_code=body.plan_code, with_dependencies=body.with_dependencies,
            actor_id=actor_id, actor_email=actor_email,
        )


@router.post("/api/v1/platform/institutions/{institution_id}/profile")
async def update_profile(institution_id: str, body: UpdateProfileRequest, ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    actor_id, actor_email = _actor(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await service.update_profile(
            session,
            institution_id=institution_id,
            fields=body.model_dump(exclude_none=True),
            actor_id=actor_id,
            actor_email=actor_email,
        )


@router.post("/api/v1/platform/institutions/{institution_id}/status")
async def set_status(institution_id: str, body: SetStatusRequest, ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    actor_id, actor_email = _actor(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await service.set_status(
            session, institution_id=institution_id, status=body.status,
            actor_id=actor_id, actor_email=actor_email,
        )


@router.get("/api/v1/platform/audit")
async def audit(institution_id: str = "", limit: int = 50, ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await service.list_audit(session, institution_id=institution_id, limit=limit)


@router.post("/api/v1/platform/support-sessions", status_code=201)
async def open_support(body: OpenSupportRequest, ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    actor_id, actor_email = _actor(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await service.open_support(
            session, institution_id=body.institution_id, reason=body.reason,
            actor_id=actor_id, actor_email=actor_email,
        )


@router.post("/api/v1/platform/support-sessions/close")
async def close_support(body: CloseSupportRequest, ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    actor_id, actor_email = _actor(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await service.close_support(session, session_id=body.session_id, actor_id=actor_id, actor_email=actor_email)


@router.get("/api/v1/platform/institutions/{institution_id}/clients")
async def list_clients(institution_id: str, ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await service.list_clients(session, institution_id=institution_id)


@router.post("/api/v1/platform/institutions/{institution_id}/clients")
async def set_client(institution_id: str, body: SetClientRequest, ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    actor_id, actor_email = _actor(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await service.set_client(
            session, institution_id=institution_id, client_code=body.client_code,
            enabled=body.enabled, priority=body.priority, reason=body.reason, actor_id=actor_id, actor_email=actor_email,
        )


@router.post("/api/v1/platform/institutions/{institution_id}/clients/{client_code}/rotate-secret")
async def rotate_client_secret(
    institution_id: str, client_code: str, body: RotateClientRequest,
    ctx: AuthContext = Depends(authorize()),
):
    service.require_super_admin(ctx)
    actor_id, actor_email = _actor(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await service.rotate_client_secret(
            session, institution_id=institution_id, client_code=client_code,
            reason=body.reason, actor_id=actor_id, actor_email=actor_email,
        )


@router.put("/api/v1/platform/institutions/{institution_id}/clients/{client_code}/scopes")
async def set_client_scopes(
    institution_id: str, client_code: str, body: SetClientScopesRequest,
    ctx: AuthContext = Depends(authorize()),
):
    service.require_super_admin(ctx)
    actor_id, actor_email = _actor(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await service.set_client_scopes(
            session, institution_id=institution_id, client_code=client_code,
            scopes=body.scopes, reason=body.reason,
            actor_id=actor_id, actor_email=actor_email,
        )


@router.post("/api/v1/platform/institutions/{institution_id}/clients/{client_code}/revoke")
async def revoke_client(
    institution_id: str, client_code: str, body: RevokeClientRequest,
    ctx: AuthContext = Depends(authorize()),
):
    service.require_super_admin(ctx)
    actor_id, actor_email = _actor(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await service.revoke_client(
            session, institution_id=institution_id, client_code=client_code,
            reason=body.reason, actor_id=actor_id, actor_email=actor_email,
        )


@router.get("/api/v1/platform/institutions/{institution_id}/clients/{client_code}/functions")
async def list_functions(institution_id: str, client_code: str, ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await service.list_functions(session, institution_id=institution_id, client_code=client_code)


@router.get("/api/v1/platform/institutions/{institution_id}/users")
async def institution_users(institution_id: str, limit: int = 100, role: str = "", ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await service.list_users(
            session, institution_id=institution_id, limit=limit, role=role,
            actor_id=ctx.user_id, actor_email=ctx.email,
        )


@router.get("/api/v1/platform/support-sessions")
async def list_support(limit: int = 20, ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await service.list_sessions(session, limit=limit)


@router.get("/api/v1/platform/support-sessions/{session_id}/diagnostics")
async def support_diagnostics(session_id: str, ctx: AuthContext = Depends(authorize())):
    service.require_super_admin(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await service.support_diagnostics(
            session, session_id=session_id, actor_id=ctx.user_id
        )


@router.get("/api/v1/platform/institutions/{institution_id}/capabilities")
async def get_capabilities(institution_id: str, template: str | None = None, ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await service.get_matrix(session, institution_id=institution_id, template=template)


@router.post("/api/v1/platform/institutions/{institution_id}/capabilities")
async def set_capability(institution_id: str, body: SetCapabilityRequest, ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    actor_id, actor_email = _actor(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await service.set_capability(
            session, institution_id=institution_id, persona=body.persona,
            capability=body.capability, allowed=body.allowed, reason=body.reason,
            actor_id=actor_id, actor_email=actor_email,
        )


@router.get("/api/v1/platform/institutions/{institution_id}/personas")
async def get_personas(institution_id: str, ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await service.get_persona_structure(session, institution_id=institution_id)


@router.post("/api/v1/platform/institutions/{institution_id}/personas")
async def set_persona(institution_id: str, body: SetPersonaPresenceRequest, ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    actor_id, actor_email = _actor(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await service.set_persona_presence(
            session, institution_id=institution_id, persona=body.persona,
            present=body.present, actor_id=actor_id, actor_email=actor_email,
        )


@router.post("/api/v1/platform/institutions/{institution_id}/capability-template")
async def set_template(institution_id: str, body: SetCapabilityTemplateRequest, ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    actor_id, actor_email = _actor(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await service.set_capability_template(
            session, institution_id=institution_id, template=body.template,
            actor_id=actor_id, actor_email=actor_email,
        )


@router.get("/api/v1/platform/org-presets")
async def scope_presets(ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    from app.services.scope_preset_service import list_presets

    return {"presets": list_presets()}


@router.get("/api/v1/platform/institutions/{institution_id}/org-structure")
async def get_org_structure(institution_id: str, ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await service.get_org_structure(session, institution_id=institution_id)


@router.post("/api/v1/platform/institutions/{institution_id}/org-structure/preset")
async def apply_scope_preset(institution_id: str, body: ApplyScopePresetRequest, ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    actor_id, actor_email = _actor(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await service.apply_scope_preset(
            session, institution_id=institution_id, preset=body.preset,
            root_admin_user_id=body.root_admin_user_id,
            actor_id=actor_id, actor_email=actor_email,
        )


@router.post("/api/v1/platform/institutions/{institution_id}/org-structure/assignments")
async def assign_org_bundle(institution_id: str, body: AssignScopeBundleRequest, ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    actor_id, actor_email = _actor(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await service.assign_org_bundle(
            session, institution_id=institution_id, user_id=body.user_id,
            scope_node_id=body.scope_node_id, bundle_id=body.bundle_id,
            inherit=body.inherit, actor_id=actor_id, actor_email=actor_email,
        )


@router.post("/api/v1/platform/institutions/{institution_id}/org-structure/bundles")
async def save_bundle(institution_id: str, body: SaveRoleBundleRequest, ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    actor_id, actor_email = _actor(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await service.upsert_role_bundle(
            session, institution_id=institution_id, code=body.code, name=body.name,
            capabilities=body.capabilities, actor_id=actor_id, actor_email=actor_email,
        )


# ── Setup & customization workspace ──────────────────────────────────────
from app.modules.platform import groups_service as _groups  # noqa: E402
from app.modules.platform import roles_service as _roles  # noqa: E402
from app.modules.platform import tokens_service as _tokens  # noqa: E402


@router.get("/api/v1/platform/institutions/{institution_id}/groups")
async def list_groups(institution_id: str, ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return {"items": await _groups.list_groups(session, institution_id)}


@router.post("/api/v1/platform/institutions/{institution_id}/groups", status_code=201)
async def save_group(institution_id: str, body: SaveGroupRequest, ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    actor_id, actor_email = _actor(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await _groups.save_group(
            session, institution_id=institution_id, group_id=body.group_id,
            group_key=body.group_key, name=body.name, description=body.description,
            is_active=body.is_active, actor_id=actor_id, actor_email=actor_email,
        )


@router.delete("/api/v1/platform/institutions/{institution_id}/groups/{group_id}")
async def delete_group(institution_id: str, group_id: str, ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    actor_id, actor_email = _actor(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await _groups.delete_group(
            session, institution_id=institution_id, group_id=group_id,
            actor_id=actor_id, actor_email=actor_email,
        )


@router.post("/api/v1/platform/institutions/{institution_id}/groups/members")
async def group_member(institution_id: str, body: GroupMemberRequest, ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    actor_id, actor_email = _actor(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await _groups.change_member(
            session, institution_id=institution_id, group_id=body.group_id,
            user_id=body.user_id, add=True, actor_id=actor_id, actor_email=actor_email,
        )


@router.post("/api/v1/platform/institutions/{institution_id}/groups/members/remove")
async def group_member_remove(institution_id: str, body: GroupMemberRequest, ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    actor_id, actor_email = _actor(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await _groups.change_member(
            session, institution_id=institution_id, group_id=body.group_id,
            user_id=body.user_id, add=False, actor_id=actor_id, actor_email=actor_email,
        )


@router.post("/api/v1/platform/institutions/{institution_id}/groups/roles")
async def group_role(institution_id: str, body: GroupRoleRequest, ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    actor_id, actor_email = _actor(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await _groups.change_group_role(
            session, institution_id=institution_id, group_id=body.group_id,
            role_key=body.role_key, scope_type=body.scope_type, scope_id=body.scope_id,
            add=True, actor_id=actor_id, actor_email=actor_email,
        )


@router.post("/api/v1/platform/institutions/{institution_id}/groups/roles/remove")
async def group_role_remove(institution_id: str, body: GroupRoleRequest, ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    actor_id, actor_email = _actor(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await _groups.change_group_role(
            session, institution_id=institution_id, group_id=body.group_id,
            role_key=body.role_key, scope_type=body.scope_type, scope_id=body.scope_id,
            add=False, actor_id=actor_id, actor_email=actor_email,
        )


@router.get("/api/v1/platform/institutions/{institution_id}/tokens")
async def list_tokens(institution_id: str, ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return {"items": await _tokens.list_tokens(session, institution_id)}


@router.post("/api/v1/platform/institutions/{institution_id}/tokens", status_code=201)
async def create_token(institution_id: str, body: CreateTokenRequest, ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    actor_id, actor_email = _actor(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await _tokens.create_token(
            session, institution_id=institution_id, name=body.name,
            role_keys=body.role_keys, scope_type=body.scope_type, scope_id=body.scope_id,
            expires_days=body.expires_days, actor_id=actor_id, actor_email=actor_email,
        )


@router.post("/api/v1/platform/institutions/{institution_id}/tokens/revoke")
async def revoke_token(institution_id: str, body: TokenActionRequest, ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    actor_id, actor_email = _actor(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await _tokens.revoke_token(
            session, institution_id=institution_id, token_id=body.token_id,
            actor_id=actor_id, actor_email=actor_email,
        )
from app.modules.platform import setup_service as _setup  # noqa: E402


@router.get("/api/v1/platform/institutions/{institution_id}/roles")
async def list_roles(institution_id: str, ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return {"items": await _roles.list_roles(session, institution_id)}


@router.post("/api/v1/platform/institutions/{institution_id}/roles", status_code=201)
async def save_role(institution_id: str, body: SaveRoleRequest, ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    actor_id, actor_email = _actor(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await _roles.save_role(
            session, institution_id=institution_id, role_key=body.role_key,
            name=body.name, description=body.description, axis=body.axis,
            scope_class=body.scope_class, rank=body.rank,
            use_static_floor=body.use_static_floor, permissions=body.permissions,
            actor_id=actor_id, actor_email=actor_email,
        )


@router.delete("/api/v1/platform/institutions/{institution_id}/roles/{role_key}")
async def delete_role(institution_id: str, role_key: str, ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    actor_id, actor_email = _actor(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await _roles.delete_role(
            session, institution_id=institution_id, role_key=role_key,
            actor_id=actor_id, actor_email=actor_email,
        )


@router.post("/api/v1/platform/institutions/{institution_id}/roles/{role_key}/capabilities")
async def save_role_capabilities(
    institution_id: str, role_key: str, body: RoleCapabilitiesRequest,
    ctx: AuthContext = Depends(authorize(platform_admin=True)),
):
    service.require_super_admin(ctx)
    actor_id, actor_email = _actor(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await _roles.save_role_capabilities(
            session, institution_id=institution_id, role_key=role_key,
            capabilities=body.capabilities, actor_id=actor_id, actor_email=actor_email,
        )


@router.post("/api/v1/platform/institutions/{institution_id}/roles/assignments")
async def assign_role(institution_id: str, body: AssignRoleRequest, ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    actor_id, actor_email = _actor(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await _roles.assign_role(
            session, institution_id=institution_id, user_id=body.user_id,
            role_key=body.role_key, scope_type=body.scope_type, scope_id=body.scope_id,
            actor_id=actor_id, actor_email=actor_email,
        )


@router.post("/api/v1/platform/institutions/{institution_id}/roles/assignments/remove")
async def unassign_role(institution_id: str, body: RoleActionRequest, ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    actor_id, actor_email = _actor(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await _roles.unassign_role(
            session, institution_id=institution_id, user_id=body.user_id,
            role_key=body.role_key, actor_id=actor_id, actor_email=actor_email,
        )


@router.post("/api/v1/platform/institutions/{institution_id}/roles/effective-access")
async def effective_access(institution_id: str, body: RoleActionRequest, ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await _roles.effective_access(
            session, institution_id=institution_id, user_id=body.user_id
        )


@router.post("/api/v1/platform/setup/drafts", status_code=201)
async def save_setup_draft(body: SaveSetupDraftRequest, ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    actor_id, actor_email = _actor(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await _setup.save_draft(
            session, draft_id=body.draft_id, institution_id=body.institution_id,
            mode=body.mode, config=body.config, actor_id=actor_id, actor_email=actor_email,
        )


@router.get("/api/v1/platform/setup/drafts")
async def list_setup_drafts(institution_id: str | None = None, ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return {"items": await _setup.list_drafts(session, institution_id)}


@router.get("/api/v1/platform/setup/drafts/{draft_id}")
async def get_setup_draft(draft_id: str, ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await _setup.get_draft(session, draft_id)


@router.post("/api/v1/platform/setup/preview")
async def preview_setup(body: PreviewSetupRequest, ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await _setup.preview(
            session, institution_id=body.institution_id,
            config=body.config, persona=body.persona,
        )


@router.post("/api/v1/platform/setup/publish")
async def publish_setup(body: PublishSetupRequest, ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    actor_id, actor_email = _actor(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await _setup.publish(
            session, draft_id=body.draft_id, reason=body.reason,
            actor_id=actor_id, actor_email=actor_email,
        )


@router.post("/api/v1/platform/setup/operators", status_code=201)
async def provision_operator(body: ProvisionOperatorRequest, ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    actor_id, actor_email = _actor(ctx)
    factory = get_session_factory()
    async with factory() as session:
        locked = (
            await session.execute(
                select(TenantOnboardingRecord.id)
                .where(TenantOnboardingRecord.institution_id == body.institution_id)
                .limit(1)
            )
        ).scalar_one_or_none()
        if locked is None:
            # F3: already-active units need no onboarding handover snapshot;
            # Super Admin can provision operational users (e.g. accountant)
            # directly from Platform Console. Pre-live units still require it.
            from app.models.institution import Institution

            inst = await session.get(Institution, body.institution_id)
            if inst is None or inst.status != "active":
                raise HTTPException(status_code=403, detail={"error_code": "HANDOVER_GATE_BLOCKED"})
        for item in body.responsibilities:
            role = str(item.get("role") or item.get("persona") or "")
            if role not in {"admin", "accountant"}:
                raise HTTPException(
                    status_code=400,
                    detail={"error_code": "INVALID_OPERATOR_ROLE", "role": role},
                )
        return await _setup.provision_operator(
            session, institution_id=body.institution_id, name=body.name,
            email=body.email, responsibilities=body.responsibilities,
            actor_id=actor_id, actor_email=actor_email,
        )


@router.post("/api/v1/platform/setup/operators/reset-password")
async def reset_operator_password(body: OperatorActionRequest, ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    actor_id, actor_email = _actor(ctx)
    factory = get_session_factory()
    async with factory() as session:
        locked = (
            await session.execute(
                select(TenantOnboardingRecord.id)
                .where(TenantOnboardingRecord.institution_id == body.institution_id)
                .limit(1)
            )
        ).scalar_one_or_none()
        if locked is None:
            raise HTTPException(status_code=403, detail={"error_code": "HANDOVER_GATE_BLOCKED"})
        return await _setup.reset_operator_password(
            session, institution_id=body.institution_id, user_id=body.user_id,
            actor_id=actor_id, actor_email=actor_email,
        )


@router.post("/api/v1/platform/setup/operators/revoke")
async def revoke_operator(body: OperatorActionRequest, ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    actor_id, actor_email = _actor(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await _setup.revoke_operator(
            session, institution_id=body.institution_id, user_id=body.user_id,
            actor_id=actor_id, actor_email=actor_email,
        )


@router.post("/api/v1/platform/setup/gates/validate")
async def validate_onboarding_gates(
    body: ValidateGatesRequest, ctx: AuthContext = Depends(authorize(platform_admin=True))
):
    service.require_super_admin(ctx)
    result = validate_all_gates(
        body.gates, archetype=body.archetype, state=body.state,
        today=utc_now().date(), mode=body.mode,
        prior_locked_sha256=body.prior_locked_sha256,
    )
    return {
        "valid": result.valid,
        "issues": [asdict(issue) for issue in result.issues],
        "has_pending_exceptions": result.has_pending_exceptions,
    }


@router.post("/api/v1/platform/setup/onboarding/publish")
async def publish_tenant_onboarding(
    body: PublishOnboardingRequest, ctx: AuthContext = Depends(authorize(platform_admin=True))
):
    service.require_super_admin(ctx)
    actor_id, actor_email = _actor(ctx)
    factory = get_session_factory()
    async with factory() as session:
        try:
            result = await publish_onboarding(
                session, institution_id=body.institution_id, gates=body.gates,
                archetype=body.archetype, state=body.state, today=utc_now().date(),
                mode=body.mode, prior_locked_sha256=body.prior_locked_sha256,
                reason=body.reason, actor_id=actor_id, actor_email=actor_email,
            )
        except GatesNotClearedError as exc:
            raise HTTPException(
                status_code=409,
                detail={"error_code": "GATES_NOT_CLEARED",
                        "issues": [asdict(issue) for issue in exc.issues]},
            ) from exc
        await session.commit()
    return {
        "onboarding_record_id": result.onboarding_record_id,
        "payload_sha256": result.payload_sha256,
        "version": result.version,
        "status": result.status,
        "counters_seeded": list(result.counters_seeded),
    }


@router.post("/api/v1/platform/setup/assets", status_code=201)
async def upload_onboarding_asset(
    institution_id: str = Form(...),
    kind: str = Form(...),
    doc_subtype: str | None = Form(None),
    file: UploadFile = File(...),
    ctx: AuthContext = Depends(authorize(platform_admin=True)),
):
    service.require_super_admin(ctx)
    allowed = {
        "onboarding_logo", "onboarding_letterhead", "onboarding_signature",
        "onboarding_seal", "onboarding_contract",
    }
    if kind not in allowed:
        raise HTTPException(status_code=400, detail={"error_code": "UNKNOWN_ASSET_KIND"})
    actor_id, _ = _actor(ctx)
    factory = get_session_factory()
    async with factory() as session:
        locked = (
            await session.execute(
                select(TenantOnboardingRecord.id)
                .where(TenantOnboardingRecord.institution_id == institution_id)
                .limit(1)
            )
        ).scalar_one_or_none()
        if locked is not None:
            raise HTTPException(status_code=409, detail={"error_code": "ONBOARDING_LOCKED"})
        try:
            artifact = await ArtifactService.upload(
                session, data=await file.read(),
                file_name=file.filename or "asset",
                mime_type=file.content_type or "application/octet-stream",
                kind=kind, entity_type="onboarding", owner_id=actor_id,
                institution_id=institution_id, actor_id=actor_id,
            )
        except ArtifactServiceError as exc:
            raise HTTPException(status_code=exc.status_code,
                                detail={"error_code": exc.code, "message": exc.message}) from exc
        await session.commit()
    return {
        "storage_key": artifact.storage_path, "sha256": artifact.sha256,
        "mime": artifact.mime, "size_bytes": artifact.size_bytes,
        "doc_subtype": doc_subtype,
    }


@router.post("/api/v1/platform/setup/handover")
async def handover_tenant(
    body: HandoverRequest, ctx: AuthContext = Depends(authorize(platform_admin=True))
):
    service.require_super_admin(ctx)
    actor_id, actor_email = _actor(ctx)
    factory = get_session_factory()
    async with factory() as session:
        try:
            result = await handover_onboarding(
                session, institution_id=body.institution_id,
                operator_name=body.operator_name, operator_email=body.operator_email,
                actor_id=actor_id, actor_email=actor_email,
                reason=body.reason or "Onboarding handover complete",
            )
        except OnboardingNotLockedError as exc:
            raise HTTPException(status_code=403, detail={"error_code": "HANDOVER_GATE_BLOCKED",
                                                         "message": str(exc)}) from exc
        except HandoverCredentialError as exc:
            raise HTTPException(status_code=502, detail={"error_code": "CREDENTIAL_FAILED",
                                                         "message": str(exc)}) from exc
        except OnboardingServiceError as exc:
            raise HTTPException(status_code=400, detail={"error_code": "HANDOVER_FAILED",
                                                         "message": str(exc)}) from exc
        await session.commit()
    if result.already_handed_over:
        return result.replay()
    return {
        "already_handed_over": False,
        "operator_email": result.operator_email,
        "delivered_at": result.delivered_at.isoformat(),
        "payload_sha256_ref": result.payload_sha256_ref,
        "temporary_password": result.temporary_password,
    }


@router.get("/api/v1/platform/setup/handover/{institution_id}")
async def get_handover_state(
    institution_id: str, ctx: AuthContext = Depends(authorize(platform_admin=True))
):
    service.require_super_admin(ctx)
    factory = get_session_factory()
    async with factory() as session:
        row = (
            await session.execute(
                select(TenantHandover).where(TenantHandover.institution_id == institution_id)
            )
        ).scalar_one_or_none()
        if row is None:
            raise HTTPException(status_code=404, detail={"error_code": "NOT_HANDED_OVER"})
        return {
            "already_handed_over": True,
            "operator_email": row.operator_email,
            "delivered_at": row.delivered_at.isoformat(),
            "payload_sha256_ref": row.payload_sha256_ref,
        }


@router.post("/api/v1/platform/institutions/{institution_id}/module-seats")
async def set_seat(institution_id: str, body: SetModuleSeatRequest, ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    actor_id, actor_email = _actor(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await service.set_module_seat(
            session, institution_id=institution_id, user_id=body.user_id,
            module_code=body.module_code, enabled=body.enabled,
            actor_id=actor_id, actor_email=actor_email,
        )


@router.post("/api/v1/platform/institutions/{institution_id}/org-structure/assignments/transfer")
async def transfer_org_bundle(institution_id: str, body: TransferAssignmentRequest, ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    actor_id, actor_email = _actor(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await service.transfer_org_assignment(
            session, institution_id=institution_id, user_id=body.user_id,
            from_unit_id=body.from_unit_id, to_unit_id=body.to_unit_id,
            bundle_id=body.bundle_id, reason=body.reason,
            actor_id=actor_id, actor_email=actor_email,
        )


@router.post("/api/v1/platform/institutions/{institution_id}/org-structure/units/{unit_id}/resource")
async def link_org_resource(institution_id: str, unit_id: str, body: LinkScopeNodeResourceRequest, ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    actor_id, actor_email = _actor(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await service.link_scope_node_resource(
            session, institution_id=institution_id, unit_id=unit_id,
            resource_type=body.resource_type, resource_id=body.resource_id,
            actor_id=actor_id, actor_email=actor_email,
        )


@router.delete("/api/v1/platform/institutions/{institution_id}/org-structure/units/{unit_id}")
async def delete_scope_node(institution_id: str, unit_id: str, ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    actor_id, actor_email = _actor(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await service.delete_scope_node(
            session, institution_id=institution_id, unit_id=unit_id,
            actor_id=actor_id, actor_email=actor_email,
        )


@router.delete("/api/v1/platform/institutions/{institution_id}/org-structure/assignments/{assignment_id}")
async def revoke_org_bundle(institution_id: str, assignment_id: str, ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    actor_id, actor_email = _actor(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await service.revoke_org_assignment(
            session, institution_id=institution_id, assignment_id=assignment_id,
            actor_id=actor_id, actor_email=actor_email,
        )


# ── Control-plane reads for the six-section console ──────────────────────────

@router.get("/api/v1/platform/plans")
async def plans(ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return {"plans": await service.list_plans(session)}


@router.post("/api/v1/platform/plans")
async def save_plan(body: SavePlanRequest, ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    actor_id, actor_email = _actor(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await service.save_plan(
            session, code=body.code, name=body.name, description=body.description,
            modules=body.modules, quotas=body.quotas, feature_flags=body.feature_flags,
            is_active=body.is_active, actor_id=actor_id, actor_email=actor_email,
        )


@router.get("/api/v1/platform/institutions/{institution_id}/subscription")
async def subscription(institution_id: str, ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await service.subscription(session, institution_id=institution_id)


@router.get("/api/v1/platform/institutions/{institution_id}/domains")
async def domains(institution_id: str, ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await service.list_domains(session, institution_id=institution_id)


@router.post("/api/v1/platform/institutions/{institution_id}/domains")
async def set_domain(institution_id: str, body: SetDomainRequest, ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    actor_id, actor_email = _actor(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await service.set_domain(
            session, institution_id=institution_id, domain=body.domain,
            is_primary=body.is_primary, actor_id=actor_id, actor_email=actor_email,
        )


@router.post("/api/v1/platform/institutions/{institution_id}/functions")
async def set_function(institution_id: str, body: SetFunctionRequest, ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    actor_id, actor_email = _actor(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await service.set_function(
            session, institution_id=institution_id, client_code=body.client_code,
            function_code=body.function_code, enabled=body.enabled,
            actor_id=actor_id, actor_email=actor_email,
        )


@router.get("/api/v1/platform/institutions/{institution_id}/usage")
async def usage(institution_id: str, ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await service.usage(session, institution_id=institution_id)


@router.get("/api/v1/platform/fleet")
async def fleet(ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await service.fleet(session)


@router.get("/api/v1/platform/institutions/{institution_id}/rooms")
async def tenant_rooms(institution_id: str, ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await service.list_tenant_rooms(session, institution_id=institution_id)


@router.post("/api/v1/platform/institutions/{institution_id}/starter-kit")
async def seed_starter_kit(institution_id: str, ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    actor_id, actor_email = _actor(ctx)
    factory = get_session_factory()
    async with factory() as session:
        out = await service.seed_starter_kit(
            session, institution_id=institution_id,
            actor_id=actor_id, actor_email=actor_email,
        )
        await session.commit()
        return out


@router.post("/api/v1/platform/fleet/{profile_id}/room")
async def assign_board_room(profile_id: int, body: AssignBoardRoomRequest, ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    actor_id, actor_email = _actor(ctx)
    factory = get_session_factory()
    async with factory() as session:
        out = await service.assign_board_room(
            session, profile_id=profile_id, room_id=body.room_id,
            actor_id=actor_id, actor_email=actor_email,
        )
        await session.commit()
        return out


@router.post("/api/v1/platform/fleet/{profile_id}/status")
async def set_board_status(profile_id: int, body: SetBoardStatusRequest, ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    actor_id, actor_email = _actor(ctx)
    factory = get_session_factory()
    async with factory() as session:
        out = await service.set_board_status(
            session, profile_id=profile_id, status=body.status,
            actor_id=actor_id, actor_email=actor_email,
        )
        await session.commit()
        return out


@router.post("/api/v1/platform/fleet/{profile_id}/command")
async def issue_board_command(profile_id: int, body: IssueBoardCommandRequest, ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    actor_id, actor_email = _actor(ctx)
    factory = get_session_factory()
    async with factory() as session:
        out = await service.issue_board_command(
            session, profile_id=profile_id, command=body.command,
            delay_seconds=body.delay_seconds, reason=body.reason,
            actor_id=actor_id, actor_email=actor_email,
        )
        await session.commit()
        return out


@router.get("/api/v1/platform/fleet/{profile_id}/commands")
async def board_command_history(profile_id: int, limit: int = 20, ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return {"items": await service.list_board_commands(session, profile_id=profile_id, limit=limit)}


@router.get("/api/v1/platform/firmware/releases")
async def list_firmware_releases(ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return {"items": await service.list_firmware_releases(session)}


@router.post("/api/v1/platform/firmware/releases", status_code=201)
async def create_firmware_release(
    version: str = Form(...),
    release_notes: str = Form(""),
    force: bool = Form(True),
    rollout_percentage: int = Form(0),
    flutter_version: str = Form(""),
    file: UploadFile = File(...),
    ctx: AuthContext = Depends(authorize(platform_admin=True)),
):
    """Stage a release (stores the installer only — nothing reaches boards)."""
    service.require_super_admin(ctx)
    actor_id, actor_email = _actor(ctx)
    content = await file.read()
    factory = get_session_factory()
    async with factory() as session:
        out = await service.create_firmware_release(
            session, version=version, flutter_version=flutter_version,
            release_notes=release_notes, force=force,
            rollout_percentage=rollout_percentage, content=content,
            actor_id=actor_id, actor_email=actor_email,
        )
        await session.commit()
        return out


@router.post("/api/v1/platform/firmware/releases/{release_id}/activate")
async def activate_firmware_release(
    release_id: str, body: FirmwareRolloutRequest | None = None,
    ctx: AuthContext = Depends(authorize(platform_admin=True)),
):
    service.require_super_admin(ctx)
    actor_id, actor_email = _actor(ctx)
    factory = get_session_factory()
    async with factory() as session:
        out = await service.activate_firmware_release(
            session, release_id=release_id,
            rollout_percentage=body.rollout_percentage if body else None,
            actor_id=actor_id, actor_email=actor_email,
        )
        await session.commit()
        return out


@router.post("/api/v1/platform/firmware/releases/{release_id}/rollout")
async def set_firmware_rollout(
    release_id: str, body: FirmwareRolloutRequest,
    ctx: AuthContext = Depends(authorize(platform_admin=True)),
):
    service.require_super_admin(ctx)
    actor_id, actor_email = _actor(ctx)
    factory = get_session_factory()
    async with factory() as session:
        out = await service.set_firmware_rollout(
            session, release_id=release_id,
            rollout_percentage=body.rollout_percentage,
            actor_id=actor_id, actor_email=actor_email,
        )
        await session.commit()
        return out


@router.post("/api/v1/platform/firmware/releases/{release_id}/rollback")
async def rollback_firmware(
    release_id: str,
    ctx: AuthContext = Depends(authorize(platform_admin=True)),
):
    service.require_super_admin(ctx)
    actor_id, actor_email = _actor(ctx)
    factory = get_session_factory()
    async with factory() as session:
        out = await service.rollback_firmware(
            session, release_id=release_id,
            actor_id=actor_id, actor_email=actor_email,
        )
        await session.commit()
        return out


@router.get("/api/v1/platform/institutions/{institution_id}/automations")
async def tenant_automations(institution_id: str, ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return {"items": await service.tenant_automations(session, institution_id=institution_id)}


@router.post("/api/v1/platform/institutions/{institution_id}/automations/calendar/{action_id}/enabled")
async def set_calendar_action_enabled(
    institution_id: str, action_id: int, body: AutomationEnabledRequest,
    ctx: AuthContext = Depends(authorize(platform_admin=True)),
):
    service.require_super_admin(ctx)
    actor_id, actor_email = _actor(ctx)
    factory = get_session_factory()
    async with factory() as session:
        out = await service.set_calendar_action_enabled(
            session, institution_id=institution_id, action_id=action_id,
            enabled=body.enabled, actor_id=actor_id, actor_email=actor_email,
        )
        await session.commit()
        return out


@router.post("/api/v1/platform/institutions/{institution_id}/automations/media/{session_id}/cancel")
async def cancel_media_push(
    institution_id: str, session_id: str,
    ctx: AuthContext = Depends(authorize(platform_admin=True)),
):
    service.require_super_admin(ctx)
    actor_id, actor_email = _actor(ctx)
    factory = get_session_factory()
    async with factory() as session:
        out = await service.cancel_media_push(
            session, institution_id=institution_id, session_id=session_id,
            actor_id=actor_id, actor_email=actor_email,
        )
        await session.commit()
        return out


@router.post("/api/v1/platform/institutions/{institution_id}/automations/test")
async def test_automation(
    institution_id: str, body: AutomationTestRequest,
    ctx: AuthContext = Depends(authorize(platform_admin=True)),
):
    service.require_super_admin(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await service.test_automation(
            session, institution_id=institution_id, kind=body.kind, item_id=body.item_id,
        )


@router.get("/api/v1/platform/audit/rows")
async def audit_rows(institution_id: str = "", limit: int = 100, ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await service.audit_rows(session, institution_id=institution_id, limit=limit)


@router.get("/api/v1/platform/audit/export")
async def audit_export(institution_id: str = "", ctx: AuthContext = Depends(authorize(platform_admin=True))):
    """Full audit trail as CSV (the rows endpoint stays capped for screens)."""
    service.require_super_admin(ctx)
    factory = get_session_factory()
    async with factory() as session:
        csv_text = await service.export_audit_csv(session, institution_id=institution_id)
    import io as _io

    filename = f"tenant-audit-{institution_id}.csv" if institution_id else "platform-audit.csv"
    return StreamingResponse(
        _io.StringIO(csv_text),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# ── Phase 1: Organization shell (platform admin only) ───────────────────


class CreateOrganizationBody(BaseModel):
    name: str
    slug: str
    plan: str | None = None


class CreateOrgInstitutionBody(BaseModel):
    name: str
    slug: str
    timezone: str = settings.DEFAULT_INSTITUTION_TIMEZONE
    plan: str | None = None
    modules: list[str] | None = None
    unit_type: str = "academic"
    institution_type: str = "k12"


class AddOrgDomainBody(BaseModel):
    domain: str
    is_primary: bool = False


class AddOrgMemberBody(BaseModel):
    email: str
    org_role: str
    firebase_uid: str | None = None


class UpdateOrgMemberBody(BaseModel):
    org_role: str | None = None
    status: str | None = None


@router.post("/api/v1/platform/organizations", status_code=201)
async def create_organization(
    body: CreateOrganizationBody,
    ctx: AuthContext = Depends(authorize(platform_admin=True)),
):
    service.require_super_admin(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await org_service.create_organization(
            session, name=body.name, slug=body.slug, plan=body.plan,
            actor_id=ctx.user_id, actor_email=ctx.email,
        )


@router.get("/api/v1/platform/organizations")
async def list_organizations(ctx: AuthContext = Depends(authorize(platform_admin=True))):
    service.require_super_admin(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await org_service.list_organizations(session)


@router.get("/api/v1/platform/organizations/{organization_id}")
async def get_organization(
    organization_id: str, ctx: AuthContext = Depends(authorize(platform_admin=True))
):
    service.require_super_admin(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await org_service.get_organization(session, organization_id)


@router.post("/api/v1/platform/organizations/{organization_id}/institutions", status_code=201)
async def create_org_institution(
    organization_id: str,
    body: CreateOrgInstitutionBody,
    ctx: AuthContext = Depends(authorize(platform_admin=True)),
):
    service.require_super_admin(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await org_service.create_institution_under_organization(
            session, organization_id=organization_id, name=body.name, slug=body.slug,
            timezone=body.timezone, plan=body.plan, modules=body.modules,
            unit_type=body.unit_type, institution_type=body.institution_type,
            actor_id=ctx.user_id, actor_email=ctx.email,
        )


@router.get("/api/v1/platform/organizations/{organization_id}/domains")
async def list_org_domains(
    organization_id: str, ctx: AuthContext = Depends(authorize(platform_admin=True))
):
    service.require_super_admin(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await org_service.list_organization_domains(session, organization_id)


@router.post("/api/v1/platform/organizations/{organization_id}/domains", status_code=201)
async def add_org_domain(
    organization_id: str,
    body: AddOrgDomainBody,
    ctx: AuthContext = Depends(authorize(platform_admin=True)),
):
    service.require_super_admin(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await org_service.add_organization_domain(
            session, organization_id=organization_id, domain=body.domain,
            is_primary=body.is_primary, actor_id=ctx.user_id, actor_email=ctx.email,
        )


@router.delete("/api/v1/platform/organizations/{organization_id}/domains/{domain_id}")
async def delete_org_domain(
    organization_id: str, domain_id: str,
    ctx: AuthContext = Depends(authorize(platform_admin=True)),
):
    service.require_super_admin(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await org_service.remove_organization_domain(
            session, organization_id=organization_id, domain_id=domain_id,
            actor_id=ctx.user_id, actor_email=ctx.email,
        )


@router.get("/api/v1/platform/organizations/{organization_id}/members")
async def list_org_members(
    organization_id: str, ctx: AuthContext = Depends(authorize(platform_admin=True))
):
    service.require_super_admin(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await org_service.list_organization_members(session, organization_id)


@router.post("/api/v1/platform/organizations/{organization_id}/members", status_code=201)
async def add_org_member(
    organization_id: str,
    body: AddOrgMemberBody,
    ctx: AuthContext = Depends(authorize(platform_admin=True)),
):
    service.require_super_admin(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await org_service.add_organization_member(
            session, organization_id=organization_id, email=body.email,
            org_role=body.org_role, firebase_uid=body.firebase_uid,
            actor_id=ctx.user_id, actor_email=ctx.email,
        )


@router.patch("/api/v1/platform/organizations/{organization_id}/members/{member_id}")
async def patch_org_member(
    organization_id: str, member_id: str,
    body: UpdateOrgMemberBody,
    ctx: AuthContext = Depends(authorize(platform_admin=True)),
):
    service.require_super_admin(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await org_service.update_organization_member(
            session, organization_id=organization_id, member_id=member_id,
            org_role=body.org_role, status=body.status,
            actor_id=ctx.user_id, actor_email=ctx.email,
        )


@router.delete("/api/v1/platform/organizations/{organization_id}/members/{member_id}")
async def delete_org_member(
    organization_id: str, member_id: str,
    ctx: AuthContext = Depends(authorize(platform_admin=True)),
):
    service.require_super_admin(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await org_service.remove_organization_member(
            session, organization_id=organization_id, member_id=member_id,
            actor_id=ctx.user_id, actor_email=ctx.email,
        )
