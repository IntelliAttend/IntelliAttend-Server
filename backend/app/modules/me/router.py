"""Login is the projection target — me/capabilities is what the UI renders.

One authenticated request answers: what did this tenant buy (modules) and what
may this person do (capabilities). Platform operators get modules + empty
capabilities (their surface is /platform, not the tenant console).
"""

import logging
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select

from app.core.authorization import AuthContext, authorize
from app.core.database import get_session_factory
from app.core.rbac.permissions import Permission
from app.core.tenancy.capabilities import (
    TEMPLATES,
    persona_for_role,
    resolve_capabilities,
    resolve_structure,
)
from app.core.tenancy.repository import scope_select
from app.modules.platform.schemas import UpdateProfileRequest

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Me"])


@router.get("/api/v1/me/capabilities")
async def my_capabilities(ctx: AuthContext = Depends(authorize())):
    """Effective modules + capabilities for the signed-in person."""
    if ctx.role == "super_admin" and not ctx.institution_id:
        return {
            "tenant_id": None,
            "persona": "super_admin",
            "modules": [],
            "capabilities": [],
            "template": "platform",
        }
    if not ctx.institution_id:
        raise HTTPException(status_code=403, detail={"error_code": "TENANT_MISMATCH"})

    from app.core.tenancy.entitlements import effective_modules
    from app.models.institution_module import InstitutionModule
    from app.models.role_capability import RoleCapability

    factory = get_session_factory()
    async with factory() as session:
        factory = get_session_factory()
    try:
        async with factory() as session:
            rows = (
            await session.execute(
                scope_select(select(InstitutionModule.module_code, InstitutionModule.enabled, InstitutionModule.expires_at), InstitutionModule).where(
                    InstitutionModule.institution_id == ctx.institution_id
                )
            )
        ).all()
        modules = effective_modules([(c, bool(e), x) for c, e, x in rows], now=datetime.now(UTC))
        persona = {"admin": "admin", "principal": "principal", "hod": "hod", "faculty": "faculty", "student": "student", "watchman": "watchman"}.get(ctx.role, ctx.role)
        overrides = {
            r.capability: bool(r.allowed)
            for r in (
                await session.execute(
                    scope_select(select(RoleCapability), RoleCapability).where(RoleCapability.institution_id == ctx.institution_id, RoleCapability.persona == persona)
                )
            ).scalars().all()
        }
        from app.core.tenancy.capabilities import effective_template

        template = await effective_template(session, ctx.institution_id)
        capabilities = resolve_capabilities(
            template=template, persona=persona, modules=modules, overrides=overrides
        )
    except Exception:
        # Pre-0052 schema (rollout window): template defaults, never 500.
        return {
            "tenant_id": ctx.institution_id,
            "persona": None,
            "modules": [],
            "capabilities": [],
            "template": "departmental",
            "schema": "pre-0052",
        }
    return {
        "tenant_id": ctx.institution_id,
        "persona": persona,
        "modules": sorted(str(m) for m in modules),
        "capabilities": sorted(str(c) for c in capabilities),
        "template": template,
    }


# A dashboard is a *declaration*, not a screen: the AdminPanel renders a card
# only when its module is effective. Turning a module off removes the card and
# the API gated by the same module at the same time.
DASHBOARDS = (
    {"id": "attendance", "label": "Attendance", "module": "attendance_core", "route": "/attendance"},
    {"id": "students", "label": "Students", "module": "attendance_core", "route": "/students"},
    {"id": "sessions", "label": "Sessions", "module": "attendance_core", "route": "/sessions"},
    {"id": "timetable", "label": "Timetable", "module": "attendance_core", "route": "/timetable"},
    {"id": "admissions", "label": "Admissions", "module": "admissions", "route": "/admissions"},
    {"id": "fees", "label": "Fees", "module": "fees", "route": "/fees"},
    {"id": "exams", "label": "Exams", "module": "examinations", "route": "/exams"},
    {"id": "reports", "label": "Reports", "module": "admin_console", "route": "/reports"},
    {"id": "report-catalog", "label": "Report Catalog", "module": "admin_console", "route": "/report-catalog"},
    {"id": "smartboards", "label": "SmartBoards", "module": "smartboard", "route": "/smartboards"},
    {"id": "media-push", "label": "Media Push", "module": "media_push", "route": "/smartboards/media-push"},
    {"id": "notifications", "label": "Notifications", "module": "notifications", "route": "/notifications"},
    {"id": "messaging", "label": "Messaging", "module": "notifications", "route": "/messaging"},
    {"id": "curriculum", "label": "Curriculum", "module": "syllabus", "route": "/curriculum"},
    {"id": "leaves", "label": "Leave Approvals", "module": "leaves", "route": "/leave"},
    {"id": "resources", "label": "Resources", "module": "resources", "route": "/resources"},
    {"id": "transport", "label": "Transport", "module": "transport", "route": "/transport"},
)


def _infer_plan(modules: frozenset) -> str:
    """Backwards-compatible alias; the shared resolver lives in entitlements."""
    from app.core.tenancy.entitlements import infer_plan

    return infer_plan(modules)


@router.get("/api/v1/me/context")
async def my_context(ctx: AuthContext = Depends(authorize())):
    """The single UI source of truth: identity, plan, modules, rights, dashboards.

    The AdminPanel builds its sidebar, dashboard cards and action gates from
    this response. It must never hard-code a module/role decision.
    """
    if ctx.role == "super_admin" and not ctx.institution_id:
        return {
            "tenant_id": None,
            "role": "super_admin",
            "persona": "super_admin",
            "plan": "platform",
            "modules": [],
            "capabilities": [],
            "permissions": sorted(ctx.permissions),
            "template": "platform",
            "role_definition": None,
            "role_axis": None,
            "dashboards": [],
        }
    if not ctx.institution_id:
        raise HTTPException(status_code=403, detail={"error_code": "TENANT_MISMATCH"})

    from app.core.tenancy.entitlements import effective_modules
    from app.models.institution import Institution
    from app.models.institution_module import InstitutionModule
    from app.models.role_capability import RoleCapability

    factory = get_session_factory()
    institution = None
    surfaces: list[dict] = []
    try:
        async with factory() as session:
            inst = (
                await session.execute(
                    select(Institution).where(Institution.id == ctx.institution_id)
                )
            ).scalar_one_or_none()
            if inst is not None:
                institution = {
                    "id": inst.id,
                    "name": inst.name,
                    "legal_name": inst.legal_name,
                    "display_name": inst.display_name,
                    "code": inst.code,
                    "slug": inst.slug,
                    "institution_type": inst.institution_type,
                    "affiliation_board": inst.affiliation_board,
                    "affiliation_code": inst.affiliation_code,
                    "address_line1": inst.address_line1,
                    "address_line2": inst.address_line2,
                    "city": inst.city,
                    "state": inst.state,
                    "postal_code": inst.postal_code,
                    "country": inst.country,
                    "contact_email": inst.contact_email,
                    "contact_phone": inst.contact_phone,
                    "fiscal_year_start_month": inst.fiscal_year_start_month,
                    "progression_rule": inst.progression_rule,
                    "address": {
                        "line1": inst.address_line1,
                        "line2": inst.address_line2,
                        "city": inst.city,
                        "state": inst.state,
                        "postal_code": inst.postal_code,
                        "country": inst.country,
                    },
                    "contact": {"email": inst.contact_email, "phone": inst.contact_phone},
                    "status": inst.status,
                }
            rows = (
                await session.execute(
                    scope_select(
                        select(
                            InstitutionModule.module_code,
                            InstitutionModule.enabled,
                            InstitutionModule.expires_at,
                        ),
                        InstitutionModule,
                    ).where(InstitutionModule.institution_id == ctx.institution_id)
                )
            ).all()
            modules = effective_modules([(c, bool(e), x) for c, e, x in rows], now=datetime.now(UTC))
            # The resolved institution role is the persona when the tenant has
            # defined one (e.g. exam_cell); otherwise derive from the legacy role.
            persona = ctx.persona or persona_for_role(ctx.role)
            overrides = {
                r.capability: bool(r.allowed)
                for r in (
                    await session.execute(
                        scope_select(select(RoleCapability), RoleCapability).where(
                            RoleCapability.institution_id == ctx.institution_id,
                            RoleCapability.persona == persona,
                        )
                    )
                ).scalars().all()
            }
            from app.core.tenancy.capabilities import PERSONA_ORDER, effective_template
            from app.models.institution_persona import InstitutionPersona

            template = await effective_template(session, ctx.institution_id)

            presence_rows = {
                r.persona: bool(r.present)
                for r in (
                    await session.execute(
                        scope_select(select(InstitutionPersona), InstitutionPersona).where(
                            InstitutionPersona.institution_id == ctx.institution_id
                        )
                    )
                ).scalars().all()
            }
            presence = {p: presence_rows.get(p, True) for p in PERSONA_ORDER}
            structure = resolve_structure(
                template=template,
                modules=modules,
                presence=presence,
                overrides={(persona, cap): allowed for cap, allowed in overrides.items()},
            )
            capabilities = structure.get(persona, frozenset())
            # Only explicit OFF switches. Absence from a template is not a denial.
            capability_denied = sorted(k for k, allowed in overrides.items() if not allowed)
            from app.core.tenancy.features import effective_surfaces
            from app.modules.platform.service import CLIENT_SURFACES, SURFACE_FUNCTIONS

            surfaces = await effective_surfaces(
                session,
                ctx.institution_id,
                client_specs=CLIENT_SURFACES,
                surface_functions=SURFACE_FUNCTIONS,
                modules=modules,
            )
            from app.core.tenancy.plan_catalog import effective_plan

            plan_definition = await effective_plan(session, _infer_plan(modules))
            feature_flags = plan_definition["feature_flags"]

            from app.models.institution_role import InstitutionRole, UserRole

            assignments = (
                await session.execute(
                    select(UserRole)
                    .where(
                        UserRole.institution_id == ctx.institution_id,
                        UserRole.user_id == ctx.user_id,
                    )
                    .order_by(UserRole.granted_at.asc())
                )
            ).scalars().all()
            role_def = None
            # The first assignment may be a legacy role with no stored
            # definition. Use the first one the operator actually defined.
            for assignment in assignments:
                found = (
                    await session.execute(
                        scope_select(select(InstitutionRole), InstitutionRole).where(
                            InstitutionRole.institution_id == ctx.institution_id,
                            InstitutionRole.role_key == assignment.role_key,
                        )
                    )
                ).scalar_one_or_none()
                if found is not None:
                    role_def = found
                    break
            role_definition = (
                {
                    "role_key": role_def.role_key,
                    "name": role_def.name,
                    "axis": role_def.axis,
                    "scope_class": role_def.scope_class,
                    "use_static_floor": bool(role_def.use_static_floor),
                }
                if role_def is not None
                else None
            )
    except Exception:
        logger.exception("me/context entitlement resolution failed — returning empty context")
        # Pre-0052 schema (rollout window): never 500 the console.
        modules = frozenset()
        capabilities = frozenset()
        persona = None
        capability_denied = []
        presence = {}
        template = "departmental"
        feature_flags = {}
        role_definition = None

    module_codes = {str(m) for m in modules}
    return {
        "tenant_id": ctx.institution_id,
        "institution": institution,
        "role": ctx.role,
        "persona": persona,
        "plan": _infer_plan(modules),
        "feature_flags": feature_flags,
        "modules": sorted(module_codes),
        "surfaces": surfaces,
        "capabilities": sorted(str(c) for c in capabilities),
        "capability_denied": capability_denied,
        "persona_presence": presence,
        "authority_template": template,
        "role_definition": role_definition,
        "role_axis": (role_definition or {}).get("axis"),
        "permissions": sorted(ctx.permissions),
        "template": "departmental",
        "dashboards": [d for d in DASHBOARDS if d["module"] in module_codes],
    }


@router.get("/api/v1/me/org-units")
async def my_org_units(ctx: AuthContext = Depends(authorize())):
    """Tree nodes this person can operate in. Empty when no tree is configured."""
    from app.core.database import get_session_factory
    from app.models.org_structure import OrgAssignment, OrgUnit

    factory = get_session_factory()
    async with factory() as session:
        units = (
            await session.execute(
                select(OrgUnit).where(OrgUnit.institution_id == ctx.institution_id)
            )
        ).scalars().all()
        bound = set(
            (
                await session.execute(
                    select(OrgAssignment.org_unit_id).where(
                        OrgAssignment.institution_id == ctx.institution_id,
                        OrgAssignment.user_id == ctx.user_id,
                    )
                )
            ).scalars().all()
        )
    return {
        "units": [
            {
                "id": u.id, "code": u.code, "name": u.name,
                "kind": u.kind, "parent_id": u.parent_id,
                "bound": u.id in bound,
            }
            for u in units
        ],
    }


@router.get("/api/v1/me/scoped-context")
async def my_scoped_context(org_unit: str, ctx: AuthContext = Depends(authorize())):
    """Effective authority and data scope at one organizational node.

    The node is verified to belong to the actor's institution before any
    capability is resolved. An unknown or foreign node returns an empty,
    deny-by-default context.
    """
    from app.core.database import get_session_factory
    from app.core.tenancy.scoped import effective_capabilities, subtree, unit_chain

    factory = get_session_factory()
    async with factory() as session:
        chain = await unit_chain(session, ctx.institution_id, org_unit)
        if not chain:
            raise HTTPException(status_code=403, detail={"error_code": "UNKNOWN_ORG_UNIT"})
        caps = await effective_capabilities(
            session,
            institution_id=ctx.institution_id,
            user_id=ctx.user_id,
            unit_id=org_unit,
            role=ctx.role,
        )
        scope = await subtree(session, ctx.institution_id, org_unit)
    return {
        "institution_id": ctx.institution_id,
        "org_unit_id": org_unit,
        "ancestor_chain": chain,
        "data_scope_unit_ids": scope,
        "capabilities": sorted(c.value for c in caps),
    }


def _profile_payload(inst) -> dict:
    return {
        "id": inst.id,
        "name": inst.name,
        "legal_name": inst.legal_name,
        "display_name": inst.display_name,
        "code": inst.code,
        "slug": inst.slug,
        "institution_type": inst.institution_type,
        "affiliation_board": inst.affiliation_board,
        "affiliation_code": inst.affiliation_code,
        "address_line1": inst.address_line1,
        "address_line2": inst.address_line2,
        "city": inst.city,
        "state": inst.state,
        "postal_code": inst.postal_code,
        "country": inst.country,
        "contact_email": inst.contact_email,
        "contact_phone": inst.contact_phone,
        "fiscal_year_start_month": inst.fiscal_year_start_month,
        "progression_rule": inst.progression_rule,
        "timezone": inst.timezone,
        "status": inst.status,
    }


@router.get("/api/v1/institution/profile")
async def get_institution_profile(ctx: AuthContext = Depends(authorize())):
    """The signed-in tenant's own editable identity. Platform identity has none."""
    if not ctx.institution_id:
        raise HTTPException(status_code=403, detail={"error_code": "PLATFORM_REQUIRED"})
    from app.models.institution import Institution

    factory = get_session_factory()
    async with factory() as session:
        inst = await session.get(Institution, ctx.institution_id)
        if inst is None:
            raise HTTPException(status_code=404, detail={"error_code": "NOT_FOUND"})
        return _profile_payload(inst)


@router.put("/api/v1/institution/profile")
async def update_institution_profile(
    body: UpdateProfileRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.CONFIG_UPDATE])),
):
    """School-side edit of its own identity. The platform ledger records it."""
    if not ctx.institution_id:
        raise HTTPException(status_code=403, detail={"error_code": "PLATFORM_REQUIRED"})
    from app.modules.platform.service import update_profile

    factory = get_session_factory()
    async with factory() as session:
        result = await update_profile(
            session,
            institution_id=ctx.institution_id,
            fields=body.model_dump(exclude_none=True),
            actor_id=ctx.user_id,
            actor_email=getattr(ctx, "email", None),
        )
        return result
