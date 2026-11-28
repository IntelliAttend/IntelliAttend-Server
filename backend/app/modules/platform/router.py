from fastapi import APIRouter, Depends

from app.core.authorization import AuthContext, authorize
from app.core.database import get_session_factory
from app.modules.platform import service
from app.modules.platform.schemas import (
    CloseSupportRequest,
    CreateInstitutionRequest,
    OpenSupportRequest,
    RevokeClientRequest,
    RotateClientRequest,
    SetCapabilityRequest,
    SetClientScopesRequest,
    SetClientRequest,
    SetModuleRequest,
    SetStatusRequest,
    UpdateProfileRequest,
)

router = APIRouter(tags=["Platform"])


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


@router.get("/api/v1/platform/dashboard")
async def dashboard(ctx: AuthContext = Depends(authorize())):
    service.require_super_admin(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await service.dashboard(session)


@router.get("/api/v1/platform/catalog")
async def catalog(ctx: AuthContext = Depends(authorize())):
    service.require_super_admin(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await service.catalog(session)


@router.get("/api/v1/platform/capabilities")
async def capabilities(ctx: AuthContext = Depends(authorize())):
    service.require_super_admin(ctx)
    from app.core.tenancy.capabilities import ALL_CAPABILITIES, CAPABILITY_MODULE

    return {
        "capabilities": sorted(c.value for c in ALL_CAPABILITIES),
        "capability_module": {c.value: mod for c, mod in CAPABILITY_MODULE.items()},
    }


@router.get("/api/v1/platform/templates")
async def templates(ctx: AuthContext = Depends(authorize())):
    service.require_super_admin(ctx)
    return service.list_templates()


@router.get("/api/v1/platform/institutions")
async def institutions(q: str = "", status: str = "", ctx: AuthContext = Depends(authorize())):
    service.require_super_admin(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await service.list_institutions(session, q=q, status=status)


@router.get("/api/v1/platform/institutions/{institution_id}")
async def institution(institution_id: str, ctx: AuthContext = Depends(authorize())):
    service.require_super_admin(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await service.get_institution(session, institution_id)


@router.post("/api/v1/platform/institutions", status_code=201)
async def create_institution(body: CreateInstitutionRequest, ctx: AuthContext = Depends(authorize())):
    service.require_super_admin(ctx)
    actor_id, actor_email = _actor(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await service.create_institution(
            session, name=body.name, slug=body.slug, timezone=body.timezone, plan=body.plan, reason=body.reason,
            actor_id=actor_id, actor_email=actor_email,
        )


@router.post("/api/v1/platform/institutions/{institution_id}/modules")
async def set_module(institution_id: str, body: SetModuleRequest, ctx: AuthContext = Depends(authorize())):
    service.require_super_admin(ctx)
    actor_id, actor_email = _actor(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await service.set_module(
            session, institution_id=institution_id, module_code=body.module_code,
            enabled=body.enabled, plan_code=body.plan_code, with_dependencies=body.with_dependencies, reason=body.reason,
            actor_id=actor_id, actor_email=actor_email,
        )


@router.post("/api/v1/platform/institutions/{institution_id}/profile")
async def update_profile(institution_id: str, body: UpdateProfileRequest, ctx: AuthContext = Depends(authorize())):
    service.require_super_admin(ctx)
    actor_id, actor_email = _actor(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await service.update_profile(
            session, institution_id=institution_id, name=body.name,
            timezone=body.timezone, reason=body.reason, actor_id=actor_id, actor_email=actor_email,
        )


@router.post("/api/v1/platform/institutions/{institution_id}/status")
async def set_status(institution_id: str, body: SetStatusRequest, ctx: AuthContext = Depends(authorize())):
    service.require_super_admin(ctx)
    actor_id, actor_email = _actor(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await service.set_status(
            session, institution_id=institution_id, status=body.status, reason=body.reason,
            actor_id=actor_id, actor_email=actor_email,
        )


@router.get("/api/v1/platform/audit")
async def audit(institution_id: str = "", limit: int = 50, ctx: AuthContext = Depends(authorize())):
    service.require_super_admin(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await service.list_audit(session, institution_id=institution_id, limit=limit)


@router.post("/api/v1/platform/support-sessions", status_code=201)
async def open_support(body: OpenSupportRequest, ctx: AuthContext = Depends(authorize())):
    service.require_super_admin(ctx)
    actor_id, actor_email = _actor(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await service.open_support(
            session, institution_id=body.institution_id, reason=body.reason,
            actor_id=actor_id, actor_email=actor_email,
        )


@router.post("/api/v1/platform/support-sessions/close")
async def close_support(body: CloseSupportRequest, ctx: AuthContext = Depends(authorize())):
    service.require_super_admin(ctx)
    actor_id, actor_email = _actor(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await service.close_support(session, session_id=body.session_id, reason=body.reason, actor_id=actor_id, actor_email=actor_email)


@router.get("/api/v1/platform/institutions/{institution_id}/clients")
async def list_clients(institution_id: str, ctx: AuthContext = Depends(authorize())):
    service.require_super_admin(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await service.list_clients(session, institution_id=institution_id)


@router.post("/api/v1/platform/institutions/{institution_id}/clients")
async def set_client(institution_id: str, body: SetClientRequest, ctx: AuthContext = Depends(authorize())):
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
async def list_functions(institution_id: str, client_code: str, ctx: AuthContext = Depends(authorize())):
    service.require_super_admin(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await service.list_functions(session, institution_id=institution_id, client_code=client_code)


@router.get("/api/v1/platform/support-sessions")
async def list_support(limit: int = 20, ctx: AuthContext = Depends(authorize())):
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
async def get_capabilities(institution_id: str, template: str = "departmental", ctx: AuthContext = Depends(authorize())):
    service.require_super_admin(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await service.get_matrix(session, institution_id=institution_id, template=template)


@router.post("/api/v1/platform/institutions/{institution_id}/capabilities")
async def set_capability(institution_id: str, body: SetCapabilityRequest, ctx: AuthContext = Depends(authorize())):
    service.require_super_admin(ctx)
    actor_id, actor_email = _actor(ctx)
    factory = get_session_factory()
    async with factory() as session:
        return await service.set_capability(
            session, institution_id=institution_id, persona=body.persona,
            capability=body.capability, allowed=body.allowed, reason=body.reason,
            actor_id=actor_id, actor_email=actor_email,
        )
