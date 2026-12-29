"""Tenant-scoped settings over the real institution_settings table.

Only registered keys are exposed. The old `/api/v2/admin/settings` stub writes
nothing; this router is the authoritative tenant configuration surface.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from pydantic import BaseModel
from sqlalchemy import select

from app.core.authorization import AuthContext, authorize
from app.core.database import get_session_factory
from app.core.institution_identity import (
    IdentityMismatchError,
    assert_bands_for,
    assert_identity_agreement,
)
from app.core.rbac.permissions import Permission
from app.core.settings import get_setting, set_setting
from app.models.tenant_handover import TenantHandover

router = APIRouter(prefix="/api/v1/institution", tags=["Institution settings"])

# API name -> registered setting key. Arbitrary keys are deliberately refused.
ALLOWED = {
    "admission_number_prefix": "admission_number_prefix",
    "application_number_prefix": "application_number_prefix",
    "receipt_number_prefix": "receipt_number_prefix",
    "certificate_number_prefix": "certificate_number_prefix",
    "fiscal_year_start_month": "fiscal_year_start_month",
    "archetype": "tenant_archetype",
    "tenant_archetype": "tenant_archetype",
    "student_email_domain": "student_email_domain",
    "working_days": "working_days",
    "label_department": "label_department",
    "label_program": "label_program",
    "label_section": "label_section",
    "label_term": "label_term",
    "label_class": "label_class",
    "infrastructure_blocks": "infrastructure_blocks",
    "institution_logo_storage_path": "institution_logo_storage_path",
    "class_levels": "class_levels",
    "institution_subtype": "institution_subtype",
    "institution_bands": "institution_bands",
    "progression_rule": "progression_rule",
    "admission_types": "admission_types",
    "admission_quotas": "admission_quotas",
    "admission_services": "admission_services",
    "admission_edit_locks": "admission_edit_locks",
    "capability_template": "capability_template",
    "numbering_scope": "numbering_scope",
    "academic_year_label": "academic_year_label",
    "tenant_exit_retention_days": "tenant_exit_retention_days",
}

# Locked after handover: statutory/policy facts need a platform v2 amendment.
LOCKED_AFTER_HANDOVER = frozenset({
    "fiscal_year_start_month", "admission_number_prefix",
    "receipt_number_prefix", "certificate_number_prefix",
})


class SettingsUpdate(BaseModel):
    values: dict[str, object]
    # Scoped tenant settings: class levels belong to a program, not just the
    # whole institution. Omitted means institution scope.
    scope_type: str | None = None
    scope_id: str | None = None


class IdentityUpdate(BaseModel):
    """Self-selected institution identity (the tenant owns this)."""

    institution_type: str | None = None
    archetype: str | None = None
    institution_bands: list[str] | None = None
    institution_subtype: str | None = None
    progression_rule: str | None = None


async def locked_keys_for(session, institution_id: str) -> list[str]:
    """Keys the tenant may no longer change once credentials were handed over."""
    handed_over = (
        await session.execute(
            select(TenantHandover.id).where(
                TenantHandover.institution_id == institution_id
            )
        )
    ).scalar_one_or_none() is not None
    return sorted(LOCKED_AFTER_HANDOVER) if handed_over else []


@router.put("/identity")
async def update_institution_identity(
    body: IdentityUpdate,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.CONFIG_UPDATE])),
):
    """Let the institution choose its own type, subtype, levels and defaults.

    The super admin provisions the tenant, but the institution decides what
    it actually is. Type↔archetype agreement is still enforced here so no
    screen can render another institution kind's options. Legal facts locked
    at onboarding are not touched — only operational identity.
    """
    if not ctx.institution_id:
        raise HTTPException(status_code=403, detail={"error_code": "TENANT_MISMATCH"})
    from app.core.institution_identity import (
        ARCHETYPE_TO_TYPE,
        TYPE_TO_ARCHETYPE,
        IdentityMismatchError,
        progression_rule_for,
        validate_bands,
        validate_subtype,
        validate_type_archetype,
    )
    from app.models.institution import Institution

    factory = get_session_factory()
    async with factory() as session:
        inst = await session.get(Institution, ctx.institution_id)
        if inst is None:
            raise HTTPException(status_code=404, detail={"error_code": "NOT_FOUND"})
        new_type = body.institution_type or inst.institution_type
        # G-06: institution type is a legal identity fact once the tenant is live.
        if inst.status == "active" and body.institution_type and str(body.institution_type) != str(inst.institution_type):
            raise HTTPException(
                status_code=409,
                detail={"error_code": "INSTITUTION_TYPE_LOCKED", "message": "institution_type cannot be changed after activation"},
            )
        new_archetype = body.archetype or TYPE_TO_ARCHETYPE.get(str(new_type), "")
        if not new_archetype:
            raise HTTPException(status_code=400, detail={"error_code": "UNKNOWN_INSTITUTION_TYPE"})
        try:
            validate_type_archetype(str(new_type), new_archetype)
            bands = validate_bands(str(new_type), body.institution_bands or [])
            subtype = validate_subtype(str(new_type), body.institution_subtype)
        except IdentityMismatchError as exc:
            raise HTTPException(
                status_code=400,
                detail={"error_code": "IDENTITY_MISMATCH", "message": str(exc)},
            ) from exc
        inst.institution_type = str(new_type)
        rule = body.progression_rule or progression_rule_for(new_archetype)
        if rule not in ("annual_grade", "credit_based"):
            raise HTTPException(status_code=400, detail={"error_code": "INVALID_PROGRESSION_RULE"})
        inst.progression_rule = rule
        from app.core.settings import InvalidSettingValueError

        settings_to_write: list[tuple[str, object]] = [
            ("tenant_archetype", new_archetype),
            ("progression_rule", rule),
            ("institution_bands", bands),
        ]
        # Only write institution_subtype when a non-empty value was resolved.
        if subtype and str(subtype).strip():
            settings_to_write.append(("institution_subtype", str(subtype).strip()))
        try:
            for key, value in settings_to_write:
                await set_setting(key, value, session=session, actor_id=ctx.user_id)
        except InvalidSettingValueError as exc:
            raise HTTPException(
                status_code=422,
                detail={"error_code": "INVALID_SETTING", "message": str(exc)},
            ) from exc
        await session.commit()
        return {
            "institution_type": str(new_type),
            "archetype": new_archetype,
            "institution_bands": bands,
            "institution_subtype": subtype,
            "progression_rule": rule,
        }


@router.get("/setup-flow")
async def get_setup_flow(
    ctx: AuthContext = Depends(authorize(permissions=[Permission.CONFIG_VIEW])),
):
    """Branching setup steps for this institution type, computed from real data."""
    if not ctx.institution_id:
        raise HTTPException(status_code=403, detail={"error_code": "TENANT_MISMATCH"})
    from app.services.setup_flow_service import get_setup_flow as build_flow

    factory = get_session_factory()
    async with factory() as session:
        try:
            return await build_flow(session, ctx.institution_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail={"error_code": "NOT_FOUND", "message": str(exc)}) from exc


@router.get("/onboarding-summary")
async def get_onboarding_summary(
    ctx: AuthContext = Depends(authorize(permissions=[Permission.CONFIG_VIEW])),
):
    """Read-only identity facts this institution locked at onboarding.

    Gate payloads are already canonical and digest-bound; this endpoint only
    projects the non-secret fields an institution admin must be able to see
    (legal identity, statutory codes, pending exceptions, retention, owners).
    No secrets, vault refs or asset bytes are ever returned.
    """
    if not ctx.institution_id:
        raise HTTPException(status_code=403, detail={"error_code": "TENANT_MISMATCH"})
    from app.models.institution import Institution
    from app.models.tenant_onboarding_record import TenantOnboardingRecord

    factory = get_session_factory()
    async with factory() as session:
        inst = await session.get(Institution, ctx.institution_id)
        identity = {
            "name": inst.name if inst else None,
            "legal_name": inst.legal_name if inst else None,
            "display_name": inst.display_name if inst else None,
            "institution_type": inst.institution_type if inst else None,
            "state": inst.state if inst else None,
            "affiliation_board": inst.affiliation_board if inst else None,
            "affiliation_code": inst.affiliation_code if inst else None,
            "progression_rule": inst.progression_rule if inst else None,
        }
        row = (
            await session.execute(
                select(TenantOnboardingRecord)
                .where(TenantOnboardingRecord.institution_id == ctx.institution_id)
                .order_by(TenantOnboardingRecord.version.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if row is None:
            return {"locked": False, "version": None, "payload_sha256": None, **identity}
        payload = dict(row.payload_json or {})
        legal = dict(payload.get("legal") or {})
        codes = dict(legal.get("govt_codes") or {})
        compliance = dict(payload.get("compliance") or {})
        governance = dict(payload.get("governance") or {})
        return {
            **identity,
            "locked": True,
            "version": row.version,
            "payload_sha256": row.payload_sha256,
            "legal_name": legal.get("legal_name"),
            "entity_type": legal.get("entity_type"),
            "registration_no": legal.get("registration_no"),
            "registration_authority": legal.get("registration_authority"),
            "pan": legal.get("pan"),
            "govt_codes": codes,
            "pending_exceptions": [
                {
                    "field": e.get("field"),
                    "expected_by": e.get("expected_by"),
                    "evidence_ref": e.get("evidence_ref"),
                    "approved_by": e.get("approved_by"),
                    "approved_at": e.get("approved_at"),
                }
                for e in (legal.get("pending_exceptions") or [])
            ],
            "dpa_accepted": compliance.get("dpa_accepted"),
            "grievance_officer": compliance.get("grievance_officer"),
            "retention": compliance.get("retention"),
            "academic_owner": governance.get("academic_owner"),
            "accounts_owner": governance.get("accounts_owner"),
            "single_owner_attested": governance.get("single_owner_attested"),
        }


#: Only keys explicitly listed here may be written at a sub-institution scope.
#: Scope ids are validated against the tenant's own rows — never accepted raw.
SCOPED_KEYS = frozenset({"class_levels", "working_days"})
SCOPE_MODELS = {
    "program": "app.models.department.Program",
    "department": "app.models.department.Department",
    "campus": "app.models.campus.Campus",
    "section": "app.models.department.Section",
}


async def _validated_scope(session, tenant_id: str, scope_type: str | None, scope_id: str | None):
    """Return a scope chain tuple, or raise on a scope that is not this tenant's."""
    if not scope_type or scope_type == "institution":
        return None
    if scope_type not in SCOPE_MODELS:
        raise HTTPException(status_code=400, detail={"error_code": "INVALID_SCOPE"})
    if not scope_id:
        raise HTTPException(status_code=400, detail={"error_code": "SCOPE_ID_REQUIRED"})
    import importlib

    from app.core.tenancy.repository import scope_select

    module_name, class_name = SCOPE_MODELS[scope_type].rsplit(".", 1)
    model = getattr(importlib.import_module(module_name), class_name)
    row = await session.scalar(
        scope_select(select(model.id).where(model.id == scope_id), model)
    )
    if row is None:
        raise HTTPException(status_code=404, detail={"error_code": "SCOPE_NOT_FOUND"})
    return [(scope_type, scope_id)]


@router.get("/settings")
async def get_institution_settings(
    scope_type: str | None = Query(None),
    scope_id: str | None = Query(None),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.CONFIG_VIEW])),
):
    if not ctx.institution_id:
        raise HTTPException(status_code=403, detail={"error_code": "TENANT_MISMATCH"})
    factory = get_session_factory()
    async with factory() as session:
        chain = await _validated_scope(session, ctx.institution_id, scope_type, scope_id)
        return {
            "values": {
                api_key: await get_setting(
                    key, session=session, scope_chain=chain, exact_scope=True
                )
                for api_key, key in ALLOWED.items()
            },
            "locked_keys": await locked_keys_for(session, ctx.institution_id),
        }


@router.put("/settings")
async def update_institution_settings(
    body: SettingsUpdate,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.CONFIG_UPDATE])),
):
    if not ctx.institution_id:
        raise HTTPException(status_code=403, detail={"error_code": "TENANT_MISMATCH"})
    unknown = set(body.values) - set(ALLOWED)
    if unknown:
        raise HTTPException(status_code=400, detail={"error_code": "UNKNOWN_SETTING", "keys": sorted(unknown)})
    scoped = bool(body.scope_type and body.scope_type != "institution")
    if scoped and not set(body.values) <= SCOPED_KEYS:
        raise HTTPException(
            status_code=400,
            detail={"error_code": "SETTING_NOT_SCOPABLE", "keys": sorted(set(body.values) - SCOPED_KEYS)},
        )
    wanted_archetype = body.values.get("archetype") or body.values.get("tenant_archetype")
    wanted_bands = body.values.get("institution_bands")
    if wanted_archetype is not None or wanted_bands is not None:
        factory_check = get_session_factory()
        async with factory_check() as check:
            try:
                if wanted_archetype is not None:
                    await assert_identity_agreement(
                        check,
                        ctx.institution_id,
                        archetype=str(wanted_archetype),
                    )
                if wanted_bands is not None and isinstance(wanted_bands, (list, tuple)):
                    await assert_bands_for(
                        check, ctx.institution_id, list(wanted_bands)
                    )
            except IdentityMismatchError as exc:
                raise HTTPException(
                    status_code=400,
                    detail={"error_code": "IDENTITY_MISMATCH", "message": str(exc)},
                ) from exc
    factory = get_session_factory()
    async with factory() as session:
        handed_over = (
            await session.execute(
                select(TenantHandover.id).where(TenantHandover.institution_id == ctx.institution_id)
            )
        ).scalar_one_or_none() is not None
        if handed_over and set(body.values) & LOCKED_AFTER_HANDOVER:
            raise HTTPException(status_code=403, detail={"error_code": "SETTING_LOCKED"})
        chain = await _validated_scope(session, ctx.institution_id, body.scope_type, body.scope_id)
        for api_key, value in body.values.items():
            try:
                # Class levels can be defined per program; every other key is
                # owned at institution scope only.
                is_scoped = api_key in SCOPED_KEYS and scoped
                await set_setting(
                    ALLOWED[api_key], value, session=session, actor_id=ctx.user_id,
                    scope_type=(body.scope_type or "institution") if is_scoped else "institution",
                    scope_id=body.scope_id if is_scoped else None,
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail={"error_code": "INVALID_SETTING", "key": api_key, "message": str(exc)}) from exc
        # set_setting only flushes; without this commit the handler's
        # session closes and every save silently rolls back.
        await session.commit()
        return {
            "values": {
                api_key: await get_setting(
                    key, session=session,
                    scope_chain=chain, exact_scope=True,
                )
                for api_key, key in ALLOWED.items()
            }
        }


# ── Tenant-owned institution profile (name, logo, contact & address) ──────
# Legal facts provisioned by the super admin (legal_name, code, slug,
# institution_type, affiliation_*) stay read-only. Everything here is owned
# by the institution admin and shown immediately in /me/context.

class InstitutionProfileUpdate(BaseModel):
    name: str | None = None
    display_name: str | None = None
    contact_email: str | None = None
    contact_phone: str | None = None
    address_line1: str | None = None
    address_line2: str | None = None
    city: str | None = None
    state: str | None = None
    postal_code: str | None = None
    country: str | None = None
    timezone: str | None = None


_PROFILE_TEXT_LIMITS = {
    "name": 150, "display_name": 120, "contact_email": 255, "contact_phone": 40,
    "address_line1": 200, "address_line2": 200, "city": 100, "state": 100,
    "postal_code": 20, "country": 60, "timezone": 50,
}


async def _profile_payload(session, inst, ctx):
    from app.services.storage.r2_client import generate_presigned_url

    storage_path = await get_setting("institution_logo_storage_path", session=session) or ""
    handed_over = (
        await session.execute(
            select(TenantHandover.id).where(TenantHandover.institution_id == ctx.institution_id)
        )
    ).scalar_one_or_none() is not None
    legal_locked = inst.status == "active" or handed_over
    return {
        "id": inst.id,
        "name": inst.name,
        "legal_name": inst.legal_name,
        "display_name": inst.display_name,
        "code": inst.code,
        "slug": inst.slug,
        "status": inst.status,
        "institution_type": inst.institution_type,
        "affiliation_board": inst.affiliation_board,
        "affiliation_code": inst.affiliation_code,
        "contact_email": inst.contact_email,
        "contact_phone": inst.contact_phone,
        "address_line1": inst.address_line1,
        "address_line2": inst.address_line2,
        "city": inst.city,
        "state": inst.state,
        "postal_code": inst.postal_code,
        "country": inst.country,
        "timezone": inst.timezone,
        "logo_storage_path": storage_path,
        "logo_url": await generate_presigned_url(storage_path, expires_in=3600) if storage_path else None,
        "legal_locked": bool(legal_locked),
    }


@router.get("/profile")
async def get_institution_profile(
    ctx: AuthContext = Depends(authorize(permissions=[Permission.CONFIG_VIEW])),
):
    """Institution-owned display identity, logo and contact details."""
    if not ctx.institution_id:
        raise HTTPException(status_code=403, detail={"error_code": "TENANT_MISMATCH"})
    from app.models.institution import Institution

    factory = get_session_factory()
    async with factory() as session:
        inst = await session.get(Institution, ctx.institution_id)
        if inst is None:
            raise HTTPException(status_code=404, detail={"error_code": "NOT_FOUND"})
        return await _profile_payload(session, inst, ctx)


@router.put("/profile")
async def update_institution_profile(
    body: InstitutionProfileUpdate,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.CONFIG_UPDATE])),
):
    """Update the institution's own display name and contact/address fields."""
    if not ctx.institution_id:
        raise HTTPException(status_code=403, detail={"error_code": "TENANT_MISMATCH"})
    from app.models.institution import Institution

    patch = body.model_dump(exclude_unset=True)
    for key, value in patch.items():
        if value is None:
            continue
        if not isinstance(value, str):
            raise HTTPException(status_code=422, detail={"error_code": "INVALID_PROFILE", "field": key})
        value = value.strip()
        if key in ("name", "display_name") and not value:
            raise HTTPException(status_code=422, detail={"error_code": "INVALID_PROFILE", "field": key})
        if len(value) > _PROFILE_TEXT_LIMITS[key]:
            raise HTTPException(status_code=422, detail={"error_code": "INVALID_PROFILE", "field": key})
        if key == "contact_email" and value and ("@" not in value or len(value.split("@")) != 2):
            raise HTTPException(status_code=422, detail={"error_code": "INVALID_PROFILE", "field": key})
        patch[key] = value

    factory = get_session_factory()
    async with factory() as session:
        inst = await session.get(Institution, ctx.institution_id)
        if inst is None:
            raise HTTPException(status_code=404, detail={"error_code": "NOT_FOUND"})
        for key, value in patch.items():
            if value is not None:
                setattr(inst, key, value)
        await session.commit()
        return await _profile_payload(session, inst, ctx)


@router.post("/profile/logo")
async def upload_institution_logo(
    file: UploadFile = File(...),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.CONFIG_UPDATE])),
):
    """Upload or replace the institution's own logo (images up to 5 MB)."""
    if not ctx.institution_id:
        raise HTTPException(status_code=403, detail={"error_code": "TENANT_MISMATCH"})
    from app.models.institution import Institution
    from app.services.storage.artifact_service import ArtifactService, ArtifactServiceError

    factory = get_session_factory()
    async with factory() as session:
        try:
            artifact = await ArtifactService.upload(
                session,
                data=await file.read(),
                file_name=file.filename or "logo",
                mime_type=file.content_type or "application/octet-stream",
                kind="institution_logo",
                entity_type="institution_profile",
                owner_id=ctx.user_id,
                institution_id=ctx.institution_id,
                actor_id=ctx.user_id,
            )
        except ArtifactServiceError as exc:
            raise HTTPException(
                status_code=exc.status_code,
                detail={"error_code": exc.code, "message": exc.message},
            ) from exc
        await set_setting(
            "institution_logo_storage_path", artifact.storage_path,
            session=session, actor_id=ctx.user_id,
        )
        await session.commit()
        inst = await session.get(Institution, ctx.institution_id)
        return await _profile_payload(session, inst, ctx)


@router.delete("/profile/logo")
async def remove_institution_logo(
    ctx: AuthContext = Depends(authorize(permissions=[Permission.CONFIG_UPDATE])),
):
    """Clear the institution's own logo."""
    if not ctx.institution_id:
        raise HTTPException(status_code=403, detail={"error_code": "TENANT_MISMATCH"})
    from app.models.institution import Institution

    factory = get_session_factory()
    async with factory() as session:
        await set_setting(
            "institution_logo_storage_path", "",
            session=session, actor_id=ctx.user_id,
        )
        await session.commit()
        inst = await session.get(Institution, ctx.institution_id)
        return await _profile_payload(session, inst, ctx)
