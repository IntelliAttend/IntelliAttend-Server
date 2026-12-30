"""Institution setup workspace.

A draft is a staging area only. Gates and /me/context never read it. Publishing
writes through to the same authoritative tables every other path uses, which is
what keeps the preview honest: the wizard shows the draft projected through the
same resolvers the tenant will use after publish.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session_factory
from app.core.settings import set_setting
from app.core.tenancy.context import tenant_scope
from app.core.tenancy.versioning import bump_entitlement_version
from app.core.tenant_lifecycle import ARCHETYPES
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
    from app.services.scope_preset_service import apply_preset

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

        # 1b. Archetype drives terminology; institution_type is identity
        # metadata. They must agree before we publish a tenant that the UI
        # will render with the wrong labels.
        archetype = str(config.get("archetype") or identity.get("archetype") or "").strip()
        expected = {
            "k12": "k12_school",
            "college": "engineering_college",
            "university": "university",
            "coaching": "coaching_center",
        }.get(str(inst.institution_type or ""))
        if archetype and archetype not in ARCHETYPES:
            raise HTTPException(status_code=400, detail={"error_code": "INVALID_ARCHETYPE"})
        if archetype and expected and archetype != expected:
            raise HTTPException(
                status_code=400,
                detail={"error_code": "ARCHETYPE_TYPE_MISMATCH", "expected": expected},
            )
        if archetype:
            from app.core.institution_identity import (
                IdentityMismatchError,
                assert_identity_agreement,
                progression_rule_for,
            )

            try:
                await assert_identity_agreement(
                    session, institution_id, archetype=archetype
                )
            except IdentityMismatchError as exc:
                raise HTTPException(
                    status_code=400,
                    detail={"error_code": "IDENTITY_MISMATCH", "message": str(exc)},
                ) from exc
            await set_setting("tenant_archetype", archetype, session=session, actor_id=actor_id)
            # Progression is determined by the institution kind, not bought
            # separately: schools/coaching promote by annual grade, colleges
            # and universities run on credits/semesters.
            if not identity.get("progression_rule"):
                rule = progression_rule_for(archetype)
                inst.progression_rule = rule
                await set_setting("progression_rule", rule, session=session, actor_id=actor_id)
        bands = config.get("institution_bands") or identity.get("institution_bands")
        if bands:
            from app.core.institution_identity import (
                IdentityMismatchError,
                assert_identity_agreement,
            )

            try:
                await assert_identity_agreement(
                    session, institution_id, bands=list(bands)
                )
            except IdentityMismatchError as exc:
                raise HTTPException(
                    status_code=400,
                    detail={"error_code": "IDENTITY_MISMATCH", "message": str(exc)},
                ) from exc
            await set_setting(
                "institution_bands", list(bands), session=session, actor_id=actor_id
            )
            if not inst.institution_type and expected:
                inst.institution_type = next(
                    k for k, v in {"k12": "k12_school", "college": "engineering_college",
                                   "university": "university", "coaching": "coaching_center"}.items()
                    if v == archetype
                )
        working_days = config.get("working_days") or identity.get("working_days")
        if working_days:
            day_names = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
            normalized = [
                day_names[int(v) - 1] if isinstance(v, int) and 1 <= int(v) <= 7
                else str(v).lower()[:3]
                for v in working_days
            ]
            await set_setting("working_days", normalized, session=session, actor_id=actor_id)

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
                        enabled=True, access_mode="active",
                        activated_at=datetime.now(UTC),
                    ))
                else:
                    # enabled must stay in sync with access_mode (DB check
                    # ck_institution_modules_enabled_sync) — flipping only
                    # enabled violates the constraint on flush.
                    row.enabled = True
                    row.access_mode = "active"
                    row.disabled_at = None
            for code, row in existing.items():
                if code not in {m.value for m in wanted} and row.enabled:
                    row.enabled = False
                    row.access_mode = "disabled"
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
        # The wizard sends `org_preset`; older drafts may send `scope_preset`.
        preset = config.get("scope_preset") or config.get("org_preset")
        if preset:
            try:
                await apply_preset(
                    session, institution_id=institution_id,
                    preset=preset,
                    root_admin_user_id=config.get("root_admin_user_id", ""),
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail={"error_code": "UNKNOWN_PRESET", "message": str(exc)}) from exc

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
    await bump_entitlement_version(session, institution_id)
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
    from app.models.institution_role import UserRole as UserRoleRow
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
            await session.execute(
                select(User).where(User.email == address, User.institution_id == institution_id)
            )
        ).scalar_one_or_none()
        if existing is not None:
            raise HTTPException(status_code=409, detail={"error_code": "EMAIL_EXISTS"})

        temp_password = BoardAdminService._generate_temp_password()
        # Firebase Admin SDK is synchronous; offload it so a slow IdP call
        # cannot block the event loop while provisioning an operator (F2).
        try:
            fb_user = await asyncio.to_thread(
                firebase_auth.create_user,
                email=address, password=temp_password, display_name=name,
            )
        except firebase_auth.EmailAlreadyExistsError as exc:
            raise HTTPException(status_code=409, detail={"error_code": "EMAIL_EXISTS"}) from exc
        except Exception as exc:
            raise HTTPException(
                status_code=502, detail={"error_code": "FIREBASE_CREATION_FAILED", "message": str(exc)}
            ) from exc

        if not await asyncio.to_thread(
            BoardAdminService._verify_firebase_credentials, address, temp_password
        ):
            try:
                await asyncio.to_thread(firebase_auth.delete_user, fb_user.uid)
            except Exception:
                pass
            raise HTTPException(status_code=502, detail={"error_code": "CREDENTIAL_VERIFICATION_FAILED"})

        # users.role has a DB check constraint limited to legacy roles, while
        # user_roles.role_key carries the real (possibly custom) role. A custom
        # role with use_static_floor=False does not inherit the legacy floor.
        from app.core.constants import UserRole as UserRoleConst
        from app.core.rbac.system_roles import seed_institution_roles

        primary_role = str(responsibilities[0].get("role") or responsibilities[0].get("persona") or "admin")
        legacy_role = primary_role if primary_role in UserRoleConst.ALL_ROLES else UserRoleConst.ADMIN

        # Atomicity: the Firebase account already exists. Any DB failure below
        # must roll back and delete it so no orphan login is left behind.
        try:
            # Idempotent role seeding for pre-existing active units that were
            # created before a role (e.g. accountant) existed. Never assign a
            # role with no InstitutionRole/permission rows (zero-permission login).
            await seed_institution_roles(session, institution_id)
            from app.models.institution_role import InstitutionRole

            for item in responsibilities:
                wanted_role = str(item.get("role") or item.get("persona") or "admin")
                exists = await session.get(InstitutionRole, (institution_id, wanted_role))
                if exists is None:
                    raise HTTPException(
                        status_code=400,
                        detail={"error_code": "INVALID_OPERATOR_ROLE", "role": wanted_role},
                    )

            user_id = _new_id("usr")
            session.add(User(
                id=user_id, institution_id=institution_id, email=address, name=name,
                role=legacy_role,
                firebase_uid=fb_user.uid, auth_status="active", is_active=True,
            ))
            for item in responsibilities:
                role = str(item.get("role") or item.get("persona") or "admin")
                # Institution-wide roles are already scoped by institution_id on
                # the UserRole row. `institution` is not a legal scope_type value
                # (ck_user_roles_ck_user_roles_scope_type allows only
                # department/section/program/campus or NULL), so normalise it.
                raw_scope = str(item.get("scope_type") or "") or None
                scope_type = None if raw_scope in (None, "institution", "all") else raw_scope
                scope_id = None if scope_type is None else (str(item["scope_id"]) if item.get("scope_id") else None)
                session.add(UserRoleRow(
                    id=_new_id("ur"), institution_id=institution_id, user_id=user_id,
                    role_key=role,
                    scope_type=scope_type,
                    scope_id=scope_id,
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
        except Exception:
            await session.rollback()
            try:
                await asyncio.to_thread(firebase_auth.delete_user, fb_user.uid)
            except Exception:
                pass
            raise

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

        # Cross-tenant firebase_uid check (SECURITY DEFINER bypasses RLS)
        uid_count = (await session.execute(
            text("SELECT count_users_by_firebase_uid(:uid)"), {"uid": user.firebase_uid}
        )).scalar()
        if uid_count and uid_count > 1:
            raise HTTPException(status_code=409, detail={"error_code": "SHARED_ACCOUNT"})

        password = BoardAdminService._generate_temp_password()
        await asyncio.to_thread(firebase_auth.update_user, user.firebase_uid, password=password)
        if not await asyncio.to_thread(BoardAdminService._verify_firebase_credentials, user.email, password):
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
