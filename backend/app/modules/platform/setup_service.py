"""Institution setup workspace.

A draft is a staging area only. Gates and /me/context never read it. Publishing
writes through to the same authoritative tables every other path uses, which is
what keeps the preview honest: the wizard shows the draft projected through the
same resolvers the tenant will use after publish.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session_factory
from app.core.tenancy.context import tenant_scope
from app.modules.platform.service import record_audit


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:20]}"


def _config_payload(config: dict[str, Any]) -> str:
    return json.dumps(config, sort_keys=True, default=str)


async def save_draft(
    session: AsyncSession, *, institution_id: str | None, mode: str,
    config: dict[str, Any], actor_id: str, actor_email: str | None,
    draft_id: str | None = None,
) -> dict[str, Any]:
    """Create or update a staged configuration draft."""
    from app.models.tenant_setup_draft import TenantSetupDraft

    if mode not in {"new", "update", "subscription"}:
        raise HTTPException(status_code=400, detail={"error_code": "UNKNOWN_SETUP_MODE"})
    if mode != "new" and not institution_id:
        raise HTTPException(status_code=400, detail={"error_code": "INSTITUTION_REQUIRED"})

    if draft_id:
        row = await session.get(TenantSetupDraft, draft_id)
        if row is None or row.status == "published":
            raise HTTPException(status_code=404, detail={"error_code": "DRAFT_NOT_FOUND"})
    else:
        row = TenantSetupDraft(
            id=_new_id("setup"), created_by=actor_id, updated_by=actor_id,
            institution_id=institution_id, mode=mode,
        )
        session.add(row)

    row.institution_id = institution_id
    row.mode = mode
    row.config_json = config
    row.updated_by = actor_id
    row.updated_at = datetime.now(UTC)
    row.version = (row.version or 1) + (1 if draft_id else 0)
    await session.flush()

    await record_audit(
        session, actor_id=actor_id, actor_email=actor_email,
        institution_id=institution_id, action="SETUP_DRAFT_SAVED",
        detail={"draft_id": row.id, "mode": mode, "version": row.version},
    )
    await session.commit()
    return {
        "draft_id": row.id, "institution_id": institution_id,
        "mode": mode, "version": row.version, "status": row.status,
    }


async def get_draft(session: AsyncSession, draft_id: str) -> dict[str, Any]:
    from app.models.tenant_setup_draft import TenantSetupDraft

    row = await session.get(TenantSetupDraft, draft_id)
    if row is None:
        raise HTTPException(status_code=404, detail={"error_code": "DRAFT_NOT_FOUND"})
    return {
        "draft_id": row.id, "institution_id": row.institution_id,
        "mode": row.mode, "status": row.status, "version": row.version,
        "config": row.config_json or {},
    }


async def list_drafts(session: AsyncSession, institution_id: str | None = None) -> list[dict[str, Any]]:
    from app.models.tenant_setup_draft import TenantSetupDraft

    stmt = select(TenantSetupDraft)
    if institution_id:
        stmt = stmt.where(TenantSetupDraft.institution_id == institution_id)
    rows = (await session.execute(stmt.order_by(TenantSetupDraft.updated_at.desc()))).scalars().all()
    return [
        {
            "draft_id": r.id, "institution_id": r.institution_id, "mode": r.mode,
            "status": r.status, "version": r.version,
            "updated_at": r.updated_at.isoformat() if r.updated_at else None,
        }
        for r in rows
    ]


async def preview(
    session: AsyncSession, *, institution_id: str, config: dict[str, Any], persona: str,
) -> dict[str, Any]:
    """Project a draft into the exact /me/context shape for one persona."""
    from app.core.tenancy.access import apply_capability_denies, resolve_access
    from app.core.tenancy.capabilities import PERSONA_ORDER, resolve_structure
    from app.core.tenancy.entitlements import effective_modules, infer_plan
    from app.core.tenancy.features import effective_surfaces
    from app.core.tenancy.plan_catalog import effective_plan
    from app.modules.me.router import DASHBOARDS
    from app.modules.platform.service import CLIENT_SURFACES, SURFACE_FUNCTIONS

    def _module_rows(codes: list[str]):
        return [(code, True, None) for code in codes]

    with tenant_scope(institution_id, role="admin", status="active"):
        if "modules" in config:
            modules = effective_modules(_module_rows(config["modules"]), now=datetime.now(UTC))
        else:
            from app.core.tenancy.features import tenant_modules

            modules = await tenant_modules(session, institution_id)

        clients = {k: bool(v) for k, v in (config.get("clients") or {}).items()}
        functions = {
            tuple(key.split("/", 1)): bool(value)
            for key, value in (config.get("functions") or {}).items()
        }
        # Keep the tenant's real client priorities so the preview's ordering is
        # the same as what /me/context will return after publish.
        current = await effective_surfaces(
            session, institution_id, client_specs=CLIENT_SURFACES,
            surface_functions=SURFACE_FUNCTIONS, modules=modules,
        )
        priorities = {s["code"]: s["priority"] for s in current}
        surfaces = await effective_surfaces(
            session, institution_id, client_specs=CLIENT_SURFACES,
            surface_functions=SURFACE_FUNCTIONS, modules=modules,
            client_overrides=clients or None, function_overrides=functions or None,
            client_priorities=priorities,
        )

        overrides = {
            (p, cap): bool(value)
            for p, caps in (config.get("capabilities") or {}).items()
            for cap, value in caps.items()
        }
        presence = dict.fromkeys(PERSONA_ORDER, True)
        presence.update({k: bool(v) for k, v in (config.get("presence") or {}).items()})
        template = config.get("template", "departmental")
        structure = resolve_structure(
            template=template, modules=modules, presence=presence, overrides=overrides,
        )
        capabilities = structure.get(persona, frozenset())
        denied = {str(cap) for (p, cap), allowed in overrides.items() if p == persona and not allowed}

        access = await resolve_access(
            user_id="", role=persona, institution_id=institution_id,
            modules=frozenset(str(m) for m in modules), session=session,
        )
        permissions = apply_capability_denies(access.permissions, denied)
        plan_definition = await effective_plan(session, infer_plan(modules))

    module_codes = {str(m) for m in modules}
    return {
        "tenant_id": institution_id,
        "role": persona,
        "persona": persona,
        "plan": infer_plan(modules),
        "feature_flags": plan_definition["feature_flags"],
        "modules": sorted(module_codes),
        "surfaces": surfaces,
        "capabilities": sorted(str(c) for c in capabilities),
        "capability_denied": sorted(str(c) for c in denied),
        "persona_presence": presence,
        "authority_template": template,
        "permissions": sorted(str(p) for p in permissions),
        "dashboards": [d for d in DASHBOARDS if d["module"] in module_codes],
    }


async def publish(
    session: AsyncSession, *, draft_id: str, reason: str,
    actor_id: str, actor_email: str | None,
) -> dict[str, Any]:
    """Apply a staged draft to the authoritative tables in one transaction."""
    from app.core.tenancy.entitlements import CATALOG, ModuleStatus, parse_module
    from app.models.institution import Institution
    from app.models.institution_client import InstitutionClient
    from app.models.institution_function_override import InstitutionFunctionOverride
    from app.models.institution_module import InstitutionModule
    from app.models.institution_persona import InstitutionPersona
    from app.models.role_capability import RoleCapability
    from app.models.tenant_setup_draft import TenantSetupDraft
    from app.modules.platform.service import CLIENT_SURFACES
    from app.services.org_preset_service import apply_preset

    draft = await session.get(TenantSetupDraft, draft_id)
    if draft is None or draft.status == "published":
        raise HTTPException(status_code=404, detail={"error_code": "DRAFT_NOT_FOUND"})
    config = dict(draft.config_json or {})
    institution_id = draft.institution_id
    if not institution_id:
        raise HTTPException(status_code=400, detail={"error_code": "INSTITUTION_REQUIRED"})

    inst = await session.get(Institution, institution_id)
    if inst is None:
        raise HTTPException(status_code=404, detail={"error_code": "NOT_FOUND"})

    with tenant_scope(institution_id, role="super_admin", status="platform"):
        # 1. Identity fields (only whitelisted, non-empty values).
        identity = config.get("identity") or {}
        for key in (
            "name", "legal_name", "display_name", "institution_type", "timezone",
            "affiliation_board", "affiliation_code", "address_line1", "address_line2",
            "city", "state", "postal_code", "country", "contact_email", "contact_phone",
            "progression_rule", "fiscal_year_start_month",
        ):
            if key in identity and identity[key] not in (None, ""):
                setattr(inst, key, identity[key])

        # 2. Modules, with dependency closure validation.
        if "modules" in config:
            wanted = {parse_module(code) for code in config["modules"]}
            for module in list(wanted):
                wanted.update(CATALOG[module].requires)
            if any(CATALOG[m].status is not ModuleStatus.SHIPPING for m in wanted):
                raise HTTPException(status_code=400, detail={"error_code": "MODULE_NOT_SHIPPING"})
            existing = {
                r.module_code: r
                for r in (
                    await session.execute(
                        select(InstitutionModule).where(
                            InstitutionModule.institution_id == institution_id
                        )
                    )
                ).scalars().all()
            }
            for module in wanted:
                row = existing.get(module.value)
                if row is None:
                    session.add(InstitutionModule(
                        institution_id=institution_id, module_code=module.value,
                        enabled=True, activated_at=datetime.now(UTC),
                    ))
                else:
                    row.enabled = True
                    row.disabled_at = None
            for code, row in existing.items():
                if code not in {m.value for m in wanted} and row.enabled:
                    row.enabled = False
                    row.disabled_at = datetime.now(UTC)

        # 3. Clients and per-surface functions.
        spec_priority = {s["code"]: int(s["priority"]) for s in CLIENT_SURFACES}
        for code, enabled in (config.get("clients") or {}).items():
            row = (
                await session.execute(
                    select(InstitutionClient).where(
                        InstitutionClient.institution_id == institution_id,
                        InstitutionClient.client_code == code,
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                session.add(InstitutionClient(
                    institution_id=institution_id, client_code=code, enabled=bool(enabled),
                    priority=spec_priority.get(code, 5),
                ))
            else:
                row.enabled = bool(enabled)

        for key, enabled in (config.get("functions") or {}).items():
            client_code, _, function_code = key.partition("/")
            if not function_code:
                continue
            row = (
                await session.execute(
                    select(InstitutionFunctionOverride).where(
                        InstitutionFunctionOverride.institution_id == institution_id,
                        InstitutionFunctionOverride.client_code == client_code,
                        InstitutionFunctionOverride.function_code == function_code,
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                session.add(InstitutionFunctionOverride(
                    institution_id=institution_id, client_code=client_code,
                    function_code=function_code, enabled=bool(enabled),
                ))
            else:
                row.enabled = bool(enabled)

        # 4. Capability matrix and persona presence.
        for persona, caps in (config.get("capabilities") or {}).items():
            for capability, allowed in caps.items():
                row = (
                    await session.execute(
                        select(RoleCapability).where(
                            RoleCapability.institution_id == institution_id,
                            RoleCapability.persona == persona,
                            RoleCapability.capability == capability,
                        )
                    )
                ).scalar_one_or_none()
                if row is None:
                    session.add(RoleCapability(
                        institution_id=institution_id, persona=persona,
                        capability=capability, allowed=bool(allowed), updated_by=actor_id,
                    ))
                else:
                    row.allowed = bool(allowed)
                    row.updated_by = actor_id
        for persona, present in (config.get("presence") or {}).items():
            row = (
                await session.execute(
                    select(InstitutionPersona).where(
                        InstitutionPersona.institution_id == institution_id,
                        InstitutionPersona.persona == persona,
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                session.add(InstitutionPersona(
                    institution_id=institution_id, persona=persona, present=bool(present),
                ))
            else:
                row.present = bool(present)

        # 5. Org preset (idempotent, never overwrites edits).
        if config.get("org_preset"):
            try:
                await apply_preset(
                    session, institution_id=institution_id,
                    preset=config["org_preset"],
                    root_admin_user_id=config.get("root_admin_user_id", ""),
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail={"error_code": "UNKNOWN_PRESET", "message": str(exc)}) from exc

        # 5b. Default period grid (slot definitions) seed (idempotent).
        from app.models.slot_definition import SlotDefinition
        from datetime import time as _time

        default_slots = [
            (1, "Period 1", _time(9, 30), _time(10, 20), False, "regular", 1),
            (2, "Period 2", _time(10, 20), _time(11, 10), False, "regular", 2),
            (3, "Period 3", _time(11, 20), _time(12, 10), False, "regular", 3),
            (4, "Period 4", _time(12, 50), _time(13, 50), False, "regular", 4),
            (5, "Period 5", _time(13, 50), _time(14, 50), False, "regular", 5),
            (6, "Period 6", _time(14, 50), _time(15, 50), False, "regular", 6),
        ]
        existing_slot = (await session.execute(
            select(SlotDefinition).where(SlotDefinition.institution_id == institution_id).limit(1)
        )).scalar_one_or_none()
        if existing_slot is None:
            for pn, pname, st, et, is_break, stype, so in default_slots:
                session.add(SlotDefinition(
                    institution_id=institution_id,
                    period_number=pn,
                    period_name=pname,
                    start_time=st,
                    end_time=et,
                    is_break=is_break,
                    slot_type=stype,
                    sort_order=so,
                    scope_type="institution",
                    scope_id=None,
                    status="published",
                ))

        # 5c. Default courses + rooms seed (idempotent).

        default_courses = [
            ("GEN101", "General Studies", 3, "theory"),
            ("MATH101", "Mathematics", 4, "theory"),
            ("ENG101", "English", 3, "theory"),
        ]
        existing_course = (await session.execute(select(Course).where(Course.institution_id == institution_id).limit(1))).scalar_one_or_none()
        if existing_course is None:
            for code, name, credits, ctype in default_courses:
                session.add(Course(code=code, institution_id=institution_id, name=name, department_id="dept_default", credits=credits, short_name=code[:4], type=ctype))

        
        existing_room = (await session.execute(select(Room).where(Room.institution_id == institution_id).limit(1))).scalar_one_or_none()
        if existing_room is None:
            for i in range(1, 4):
                session.add(Room(id=f"room_{i:03d}", institution_id=institution_id, room_number=f"R{i:03d}", capacity=60, status="active", room_type="class", geofence_radius=50))

        # 5b. Academic structure seed (idempotent).
        from app.models.department import Course, Department, Program, Room, Section
        from app.models.academic_term import AcademicTerm
        from datetime import date

        dept_id = "dept_default"
        if not (await session.get(Department, dept_id)):
            session.add(Department(id=dept_id, institution_id=institution_id, name="Default Department", code="DEF"))
        prog_id = "prog_default"
        if not (await session.get(Program, prog_id)):
            session.add(Program(id=prog_id, institution_id=institution_id, department_id=dept_id, name="Default Program", code="DEF", duration_years=4))
        term_id = f"term_{institution_id}_2026-27_i-sem"
        if not (await session.get(AcademicTerm, term_id)):
            session.add(AcademicTerm(id=term_id, institution_id=institution_id, code="2026-27-I-Sem", name="I-Sem", academic_year="2026-27", semester="I-Sem", starts_on=date(2026,7,1), ends_on=date(2026,12,31), source="convention", is_current=True))
        for letter in ["A","B","C","D","E"]:
            sid = f"{institution_id.upper()}-DEFAULT-{letter}_2029"
            if not (await session.get(Section, sid)):
                session.add(Section(id=sid, institution_id=institution_id, program_id=prog_id, name=f"DEFAULT_{letter}", academic_year="2026-27", semester="I-Sem", term_id=term_id))

        # 5d. Auto-create admin user (idempotent).
        from app.models.user import User
        admin_email = (config.get("identity") or {}).get("contact_email") or f"admin@{inst.slug}.intelliattend.com"
        existing_admin = (await session.execute(
            select(User).where(User.institution_id == institution_id, User.role == "admin").limit(1)
        )).scalar_one_or_none()
        if existing_admin is None:
            session.add(User(
                id=admin_email,
                institution_id=institution_id,
                email=admin_email,
                role="admin",
                name="Institution Admin",
                is_active=True,
                auth_status="active",
                department_id="dept_default",
            ))

    # 6. Readiness and activation for a brand-new tenant.
    readiness = None
    if draft.mode == "new" and inst.status in {"provisioning", "configuring", "validating"}:
        from app.services.tenant_readiness import evaluate

        readiness = (await evaluate(session, institution_id)).as_dict()
        if readiness.get("ready"):
            from app.services.tenant_lifecycle_service import transition

            try:
                await transition(
                    session, institution_id=institution_id, action="activate",
                    actor_id=actor_id, actor_email=actor_email,
                    reason=reason or "setup published",
                )
            except Exception:
                pass  # config is published; activation can be retried explicitly

    await record_audit(
        session, actor_id=actor_id, actor_email=actor_email,
        institution_id=institution_id, action="SETUP_PUBLISHED",
        detail={
            "draft_id": draft_id, "reason": reason,
            "modules": sorted(config.get("modules") or []),
            "readiness": bool(readiness and readiness.get("ready")),
        },
    )
    draft.status = "published"
    draft.published_at = datetime.now(UTC)
    await session.commit()
    return {
        "draft_id": draft_id, "institution_id": institution_id,
        "published": True, "readiness": readiness,
    }


async def provision_operator(
    session: AsyncSession, *, institution_id: str, name: str,
    email: str | None, responsibilities: list[dict[str, Any]],
    actor_id: str, actor_email: str | None,
) -> dict[str, Any]:
    """Create a person with a portfolio of roles and one-time credentials."""
    from app.core.config import settings
    from app.models.institution import Institution
    from app.models.institution_role import UserRole
    from app.models.user import User
    from app.services.admin.board_admin_service import BoardAdminService

    if not responsibilities:
        raise HTTPException(status_code=400, detail={"error_code": "RESPONSIBILITY_REQUIRED"})
    inst = await session.get(Institution, institution_id)
    if inst is None:
        raise HTTPException(status_code=404, detail={"error_code": "NOT_FOUND"})

    from app.core.tenancy.host import tenant_hostname

    domain = getattr(settings, "STAFF_EMAIL_DOMAIN", None) or tenant_hostname(inst.slug)
    local = email or f"{inst.slug}.{name.strip().lower().replace(' ', '.')}"
    address = email or f"{local}@{domain}"
    from firebase_admin import auth as firebase_auth

    with tenant_scope(institution_id, role="super_admin", status="platform"):
        existing = (
            await session.execute(select(User).where(User.email == address))
        ).scalar_one_or_none()
        if existing is not None:
            raise HTTPException(status_code=409, detail={"error_code": "EMAIL_EXISTS"})

        temp_password = BoardAdminService._generate_temp_password()
        try:
            fb_user = firebase_auth.create_user(
                email=address, password=temp_password, display_name=name,
            )
        except firebase_auth.EmailAlreadyExistsError as exc:
            raise HTTPException(status_code=409, detail={"error_code": "EMAIL_EXISTS"}) from exc
        except Exception as exc:
            raise HTTPException(
                status_code=502, detail={"error_code": "FIREBASE_CREATION_FAILED", "message": str(exc)}
            ) from exc

        if not BoardAdminService._verify_firebase_credentials(address, temp_password):
            try:
                firebase_auth.delete_user(fb_user.uid)
            except Exception:
                pass
            raise HTTPException(status_code=502, detail={"error_code": "CREDENTIAL_VERIFICATION_FAILED"})

        user_id = _new_id("usr")
        primary = responsibilities[0]
        session.add(User(
            id=user_id, institution_id=institution_id, email=address, name=name,
            role=str(primary.get("role") or primary.get("persona") or "admin"),
            firebase_uid=fb_user.uid, auth_status="active", is_active=True,
        ))
        for item in responsibilities:
            role = str(item.get("role") or item.get("persona") or "admin")
            session.add(UserRole(
                id=_new_id("ur"), institution_id=institution_id, user_id=user_id,
                role_key=role,
                scope_type=str(item["scope_type"]) if item.get("scope_type") else None,
                scope_id=str(item["scope_id"]) if item.get("scope_id") else None,
                granted_by=actor_id,
            ))
        await record_audit(
            session, actor_id=actor_id, actor_email=actor_email,
            institution_id=institution_id, action="OPERATOR_PROVISIONED",
            detail={
                "user_id": user_id, "email": address,
                "responsibilities": responsibilities,
            },
        )
        await session.commit()

    return {
        "user_id": user_id, "email": address,
        "temporary_password": temp_password,
        "responsibilities": responsibilities,
    }


async def reset_operator_password(
    session: AsyncSession, *, institution_id: str, user_id: str,
    actor_id: str, actor_email: str | None,
) -> dict[str, Any]:
    """Issue new one-time credentials; never reveal or store the old password."""
    from firebase_admin import auth as firebase_auth

    from app.models.user import User
    from app.services.admin.board_admin_service import BoardAdminService

    with tenant_scope(institution_id, role="super_admin", status="platform"):
        user = await session.get(User, user_id)
        if user is None or user.institution_id != institution_id or not user.firebase_uid:
            raise HTTPException(status_code=404, detail={"error_code": "OPERATOR_NOT_FOUND"})
        password = BoardAdminService._generate_temp_password()
        firebase_auth.update_user(user.firebase_uid, password=password)
        if not BoardAdminService._verify_firebase_credentials(user.email, password):
            raise HTTPException(status_code=502, detail={"error_code": "CREDENTIAL_VERIFICATION_FAILED"})
        await record_audit(
            session, actor_id=actor_id, actor_email=actor_email,
            institution_id=institution_id, action="OPERATOR_PASSWORD_RESET",
            detail={"user_id": user_id, "email": user.email},
        )
        await session.commit()
    return {"user_id": user_id, "email": user.email, "temporary_password": password}


async def revoke_operator(
    session: AsyncSession, *, institution_id: str, user_id: str,
    actor_id: str, actor_email: str | None,
) -> dict[str, Any]:
    """Disable the person and invalidate their tokens. Never delete the account."""
    from app.models.user import User

    with tenant_scope(institution_id, role="super_admin", status="platform"):
        user = await session.get(User, user_id)
        if user is None or user.institution_id != institution_id:
            raise HTTPException(status_code=404, detail={"error_code": "OPERATOR_NOT_FOUND"})
        user.is_active = False
        user.permission_revoked_at = datetime.now(UTC)
        await record_audit(
            session, actor_id=actor_id, actor_email=actor_email,
            institution_id=institution_id, action="OPERATOR_REVOKED",
            detail={"user_id": user_id, "email": user.email},
        )
        await session.commit()
    return {"user_id": user_id, "revoked": True}
