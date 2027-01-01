"""Tenant-scoped settings over the real institution_settings table.

Only registered keys are exposed. The old `/api/v2/admin/settings` stub writes
nothing; this router is the authoritative tenant configuration surface.
"""

from __future__ import annotations

import io
import re
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from PIL import Image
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
from app.models.institution_setting import InstitutionSetting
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




# ── Tenant-owned institution profile, branding & watermarks ───────────────
# Legal facts provisioned by the super admin (legal_name, code, slug,
# institution_type, affiliation_*) stay read-only. All branding URLs below are
# stable, cache-busted public branding URLs — never expiring presigned URLs.

class InstitutionProfileUpdate(BaseModel):
    name: str | None = None
    display_name: str | None = None
    motto: str | None = None
    managing_trust_name: str | None = None
    established_year: int | None = None
    website_url: str | None = None
    district: str | None = None
    admissions_phone: str | None = None
    whatsapp_number: str | None = None
    contact_email: str | None = None
    contact_phone: str | None = None
    address_line1: str | None = None
    address_line2: str | None = None
    city: str | None = None
    state: str | None = None
    postal_code: str | None = None
    country: str | None = None
    timezone: str | None = None
    primary_color: str | None = None
    watermark_mode: str | None = None
    watermark_opacity: int | None = None
    watermark_placement: str | None = None
    watermark_apply_to: dict[str, bool] | None = None
    official_codes: dict[str, object] | None = None


_PROFILE_TEXT_LIMITS = {
    "name": 150, "display_name": 120, "motto": 200, "managing_trust_name": 255,
    "website_url": 300, "district": 120, "admissions_phone": 40, "whatsapp_number": 40,
    "contact_email": 255, "contact_phone": 40, "address_line1": 200, "address_line2": 200,
    "city": 100, "state": 100, "postal_code": 20, "country": 60, "timezone": 50,
    "primary_color": 7,
}
_WATERMARK_TARGETS = frozenset({"receipts", "vouchers", "admissions", "certificates", "id_cards"})
_CODE_PATTERNS = {
    "pan_number": re.compile(r"^[A-Z]{5}[0-9]{4}[A-Z]$"),
    "gstin": re.compile(r"^[0-9A-Z]{15}$"),
    "udise_code": re.compile(r"^[0-9]{11}$"),
    "affiliation_valid_until": re.compile(r"^\d{4}-\d{2}-\d{2}$"),
}


def _validate_profile_patch(body: InstitutionProfileUpdate) -> dict[str, object]:
    from app.core.timekernel.clock import validate_timezone

    patch = body.model_dump(exclude_unset=True)
    for key, value in patch.items():
        if key in ("watermark_apply_to", "official_codes", "established_year", "watermark_opacity"):
            continue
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
        if key == "website_url" and value and not value.startswith(("http://", "https://")):
            raise HTTPException(status_code=422, detail={"error_code": "INVALID_PROFILE", "field": key})
        if key == "timezone":
            try:
                validate_timezone(value)
            except ValueError as exc:
                raise HTTPException(status_code=422, detail={"error_code": "INVALID_TIMEZONE", "message": str(exc)}) from exc
        if key == "primary_color" and value and not re.fullmatch(r"#[0-9A-Fa-f]{6}", value):
            raise HTTPException(status_code=422, detail={"error_code": "INVALID_COLOR", "field": key})
        patch[key] = value

    if patch.get("established_year") is not None:
        year = patch["established_year"]
        if not isinstance(year, int) or not 1800 <= year <= datetime.now(UTC).year:
            raise HTTPException(status_code=422, detail={"error_code": "INVALID_PROFILE", "field": "established_year"})
    if patch.get("watermark_mode") is not None and patch["watermark_mode"] not in ("auto", "custom", "text", "off"):
        raise HTTPException(status_code=422, detail={"error_code": "INVALID_WATERMARK", "field": "mode"})
    if patch.get("watermark_opacity") is not None and not 8 <= patch["watermark_opacity"] <= 30:
        raise HTTPException(status_code=422, detail={"error_code": "INVALID_WATERMARK", "field": "opacity"})
    if patch.get("watermark_placement") is not None and patch["watermark_placement"] not in ("center", "tiled"):
        raise HTTPException(status_code=422, detail={"error_code": "INVALID_WATERMARK", "field": "placement"})
    if patch.get("watermark_apply_to") is not None:
        apply_to = patch["watermark_apply_to"]
        if not isinstance(apply_to, dict) or not set(apply_to) <= _WATERMARK_TARGETS or not all(isinstance(v, bool) for v in apply_to.values()):
            raise HTTPException(status_code=422, detail={"error_code": "INVALID_WATERMARK", "field": "apply_to"})
    if patch.get("official_codes") is not None:
        codes = patch["official_codes"]
        if not isinstance(codes, dict):
            raise HTTPException(status_code=422, detail={"error_code": "INVALID_OFFICIAL_CODES"})
        cleaned: dict[str, str] = {}
        for k, v in codes.items():
            if v is None or v == "":
                continue
            if not isinstance(v, str):
                raise HTTPException(status_code=422, detail={"error_code": "INVALID_OFFICIAL_CODES", "field": k})
            v = v.strip()
            pattern = _CODE_PATTERNS.get(k)
            if pattern and not pattern.fullmatch(v):
                raise HTTPException(status_code=422, detail={"error_code": "INVALID_OFFICIAL_CODES", "field": k})
            cleaned[k] = v
        patch["official_codes"] = cleaned
    return patch


async def _profile_payload(session, inst, ctx, *, suggested_color: str | None = None) -> dict[str, object]:
    from app.models.artifact import Artifact
    from app.services.branding_asset_service import brand_url

    logo_row = (
        await session.execute(
            select(InstitutionSetting.value).where(
                InstitutionSetting.institution_id == ctx.institution_id,
                InstitutionSetting.scope_type == "institution",
                InstitutionSetting.key == "institution_logo_storage_path",
            )
        )
    ).scalar_one_or_none()
    logo_storage = logo_row if isinstance(logo_row, str) and logo_row else None
    logo_sha = None
    if logo_storage:
        logo_sha = (
            await session.execute(
                select(Artifact.sha256).where(
                    Artifact.institution_id == ctx.institution_id,
                    Artifact.storage_path == logo_storage,
                ).limit(1)
            )
        ).scalar_one_or_none()
    logo_url = inst.logo_url or brand_url(inst.id, "logo", logo_sha)
    banner_url = inst.banner_url or brand_url(inst.id, "banner", _artifact_sha(session, ctx.institution_id, inst.institution_banner_storage_path))
    watermark_storage = (
        inst.watermark_custom_storage_path if inst.watermark_mode == "custom"
        else inst.watermark_auto_storage_path
    )
    watermark_url = None if inst.watermark_mode in ("off", "text") else (
        inst.watermark_url or brand_url(inst.id, "watermark", _artifact_sha(session, ctx.institution_id, watermark_storage))
    )
    handed_over = (
        inst.status == "active"
        or (
            await session.execute(
                select(TenantHandover.id).where(TenantHandover.institution_id == ctx.institution_id)
            )
        ).scalar_one_or_none() is not None
    )
    sig_seal = (
        await session.execute(
            select(Artifact.kind).where(
                Artifact.institution_id == ctx.institution_id,
                Artifact.kind.in_(["onboarding_signature", "onboarding_seal"]),
            )
        )
    ).scalars().all()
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
        "motto": inst.motto,
        "managing_trust_name": inst.managing_trust_name,
        "established_year": inst.established_year,
        "website_url": inst.website_url,
        "district": inst.district,
        "admissions_phone": inst.admissions_phone,
        "whatsapp_number": inst.whatsapp_number,
        "contact_email": inst.contact_email,
        "contact_phone": inst.contact_phone,
        "address_line1": inst.address_line1,
        "address_line2": inst.address_line2,
        "city": inst.city,
        "state": inst.state,
        "postal_code": inst.postal_code,
        "country": inst.country,
        "timezone": inst.timezone,
        "official_codes": inst.official_codes or {},
        "logo_url": logo_url,
        "branding": {
            "logo_url": logo_url,
            "banner_url": banner_url,
            "watermark_url": watermark_url,
            "primary_color": inst.primary_color,
            "suggested_primary_color": suggested_color,
            "watermark_mode": inst.watermark_mode,
            "watermark_opacity": inst.watermark_opacity,
            "watermark_placement": inst.watermark_placement,
            "watermark_apply_to": inst.watermark_apply_to or {},
            "signature_present": "onboarding_signature" in sig_seal,
            "seal_present": "onboarding_seal" in sig_seal,
        },
        "legal_locked": bool(handed_over),
    }


def _artifact_sha(session, institution_id: str, storage_path: str | None) -> str | None:
    if not storage_path:
        return None
    from app.models.artifact import Artifact
    return (
        session.execute(
            select(Artifact.sha256).where(
                Artifact.institution_id == institution_id,
                Artifact.storage_path == storage_path,
            ).limit(1)
        )
    ).scalar_one_or_none()


async def _regenerate_watermark(session, inst, ctx, actor_id: str) -> None:
    """Re-bake the active watermark artifact when opacity/placement changes."""
    from app.services.branding_asset_service import (
        bake_watermark,
        brand_url,
        fetch_asset_bytes,
        store_artifact,
    )

    is_custom = inst.watermark_mode == "custom"
    source = inst.watermark_custom_storage_path if is_custom else (
        await session.execute(
            select(InstitutionSetting.value).where(
                InstitutionSetting.institution_id == ctx.institution_id,
                InstitutionSetting.scope_type == "institution",
                InstitutionSetting.key == "institution_logo_storage_path",
            )
        )
    ).scalar_one_or_none()
    if not isinstance(source, str) or not source:
        return
    raw = await fetch_asset_bytes(source)
    if raw is None:
        return
    master = raw[0]
    try:
        with Image.open(io.BytesIO(master)) as img:
            if img.format not in ("PNG", "JPEG", "WEBP"):
                return
            master = _normalise_to_png(img)
    except Exception:
        return
    baked = bake_watermark(master, inst.watermark_opacity, inst.watermark_placement == "tiled")
    kind = "institution_watermark_custom" if is_custom else "institution_watermark_auto"
    artifact = await store_artifact(
        session, png_bytes=baked, file_name=f"{kind}.png", kind=kind,
        institution_id=ctx.institution_id, actor_id=actor_id,
    )
    if is_custom:
        inst.watermark_custom_storage_path = artifact.storage_path
    else:
        inst.watermark_auto_storage_path = artifact.storage_path
    inst.watermark_url = brand_url(inst.id, "watermark", artifact.sha256) if inst.watermark_mode not in ("off", "text") else None


def _normalise_to_png(img) -> bytes:
    import io as _io

    from PIL import ImageOps
    rgba = ImageOps.exif_transpose(img).convert("RGBA")
    rgba.thumbnail((2048, 2048), Image.Resampling.LANCZOS)
    buf = _io.BytesIO()
    rgba.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


@router.get("/profile")
async def get_institution_profile(
    ctx: AuthContext = Depends(authorize(permissions=[Permission.CONFIG_VIEW])),
):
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
    if not ctx.institution_id:
        raise HTTPException(status_code=403, detail={"error_code": "TENANT_MISMATCH"})
    from app.models.institution import Institution

    patch = _validate_profile_patch(body)
    factory = get_session_factory()
    async with factory() as session:
        inst = await session.get(Institution, ctx.institution_id)
        if inst is None:
            raise HTTPException(status_code=404, detail={"error_code": "NOT_FOUND"})
        old_opacity, old_placement, old_mode = inst.watermark_opacity, inst.watermark_placement, inst.watermark_mode
        for key, value in patch.items():
            if value is not None or key in ("motto", "managing_trust_name", "established_year", "website_url", "district", "admissions_phone", "whatsapp_number", "primary_color"):
                setattr(inst, key, value)
        if (inst.watermark_opacity, inst.watermark_placement, inst.watermark_mode) != (old_opacity, old_placement, old_mode):
            await _regenerate_watermark(session, inst, ctx, ctx.user_id)
        await session.commit()
        return await _profile_payload(session, inst, ctx)


@router.post("/profile/logo")
async def upload_institution_logo(
    file: UploadFile = File(...),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.CONFIG_UPDATE])),
):
    if not ctx.institution_id:
        raise HTTPException(status_code=403, detail={"error_code": "TENANT_MISMATCH"})
    import io

    from PIL import Image

    from app.models.institution import Institution
    from app.services.branding_asset_service import (
        bake_watermark,
        brand_url,
        dominant_color,
        normalise_image,
        store_artifact,
    )

    png = normalise_image(await file.read())
    suggested = dominant_color(png)
    factory = get_session_factory()
    async with factory() as session:
        inst = await session.get(Institution, ctx.institution_id)
        if inst is None:
            raise HTTPException(status_code=404, detail={"error_code": "NOT_FOUND"})
        artifact = await store_artifact(
            session, png_bytes=png, file_name="institution_logo.png",
            kind="institution_logo", institution_id=ctx.institution_id, actor_id=ctx.user_id,
        )
        await set_setting(
            "institution_logo_storage_path", artifact.storage_path,
            session=session, actor_id=ctx.user_id,
        )
        inst.logo_url = brand_url(inst.id, "logo", artifact.sha256)
        if not inst.primary_color:
            inst.primary_color = suggested

        baked = bake_watermark(png, inst.watermark_opacity, inst.watermark_placement == "tiled")
        wm = await store_artifact(
            session, png_bytes=baked, file_name="watermark_auto.png",
            kind="institution_watermark_auto", institution_id=ctx.institution_id, actor_id=ctx.user_id,
        )
        inst.watermark_auto_storage_path = wm.storage_path
        if inst.watermark_mode in ("auto",):
            inst.watermark_url = brand_url(inst.id, "watermark", wm.sha256)
        await session.commit()
        return await _profile_payload(session, inst, ctx, suggested_color=suggested)


@router.delete("/profile/logo")
async def remove_institution_logo(
    ctx: AuthContext = Depends(authorize(permissions=[Permission.CONFIG_UPDATE])),
):
    if not ctx.institution_id:
        raise HTTPException(status_code=403, detail={"error_code": "TENANT_MISMATCH"})
    from app.models.institution import Institution
    from app.services.branding_asset_service import brand_url

    factory = get_session_factory()
    async with factory() as session:
        inst = await session.get(Institution, ctx.institution_id)
        if inst is None:
            raise HTTPException(status_code=404, detail={"error_code": "NOT_FOUND"})
        await set_setting("institution_logo_storage_path", "", session=session, actor_id=ctx.user_id)
        inst.logo_url = None
        inst.watermark_auto_storage_path = None
        inst.watermark_url = (
            brand_url(inst.id, "watermark", _artifact_sha(session, ctx.institution_id, inst.watermark_custom_storage_path))
            if inst.watermark_mode == "custom" else None
        )
        await session.commit()
        return await _profile_payload(session, inst, ctx)


@router.post("/profile/banner")
async def upload_institution_banner(
    file: UploadFile = File(...),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.CONFIG_UPDATE])),
):
    if not ctx.institution_id:
        raise HTTPException(status_code=403, detail={"error_code": "TENANT_MISMATCH"})
    from app.models.institution import Institution
    from app.services.branding_asset_service import brand_url, normalise_image, store_artifact

    png = normalise_image(await file.read())
    factory = get_session_factory()
    async with factory() as session:
        inst = await session.get(Institution, ctx.institution_id)
        if inst is None:
            raise HTTPException(status_code=404, detail={"error_code": "NOT_FOUND"})
        artifact = await store_artifact(
            session, png_bytes=png, file_name="institution_banner.png",
            kind="institution_banner", institution_id=ctx.institution_id, actor_id=ctx.user_id,
        )
        inst.institution_banner_storage_path = artifact.storage_path
        inst.banner_url = brand_url(inst.id, "banner", artifact.sha256)
        await session.commit()
        return await _profile_payload(session, inst, ctx)


@router.delete("/profile/banner")
async def remove_institution_banner(
    ctx: AuthContext = Depends(authorize(permissions=[Permission.CONFIG_UPDATE])),
):
    if not ctx.institution_id:
        raise HTTPException(status_code=403, detail={"error_code": "TENANT_MISMATCH"})
    from app.models.institution import Institution

    factory = get_session_factory()
    async with factory() as session:
        inst = await session.get(Institution, ctx.institution_id)
        if inst is None:
            raise HTTPException(status_code=404, detail={"error_code": "NOT_FOUND"})
        inst.institution_banner_storage_path = None
        inst.banner_url = None
        await session.commit()
        return await _profile_payload(session, inst, ctx)


@router.post("/profile/watermark")
async def upload_custom_watermark(
    file: UploadFile = File(...),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.CONFIG_UPDATE])),
):
    if not ctx.institution_id:
        raise HTTPException(status_code=403, detail={"error_code": "TENANT_MISMATCH"})
    from app.models.institution import Institution
    from app.services.branding_asset_service import (
        bake_watermark,
        brand_url,
        normalise_image,
        store_artifact,
    )

    png = normalise_image(await file.read())
    factory = get_session_factory()
    async with factory() as session:
        inst = await session.get(Institution, ctx.institution_id)
        if inst is None:
            raise HTTPException(status_code=404, detail={"error_code": "NOT_FOUND"})
        baked = bake_watermark(png, inst.watermark_opacity, inst.watermark_placement == "tiled")
        artifact = await store_artifact(
            session, png_bytes=baked, file_name="watermark_custom.png",
            kind="institution_watermark_custom", institution_id=ctx.institution_id, actor_id=ctx.user_id,
        )
        inst.watermark_custom_storage_path = artifact.storage_path
        inst.watermark_mode = "custom"
        inst.watermark_url = brand_url(inst.id, "watermark", artifact.sha256)
        await session.commit()
        return await _profile_payload(session, inst, ctx)


@router.delete("/profile/watermark")
async def remove_custom_watermark(
    ctx: AuthContext = Depends(authorize(permissions=[Permission.CONFIG_UPDATE])),
):
    if not ctx.institution_id:
        raise HTTPException(status_code=403, detail={"error_code": "TENANT_MISMATCH"})
    from app.models.institution import Institution
    from app.services.branding_asset_service import brand_url

    factory = get_session_factory()
    async with factory() as session:
        inst = await session.get(Institution, ctx.institution_id)
        if inst is None:
            raise HTTPException(status_code=404, detail={"error_code": "NOT_FOUND"})
        inst.watermark_custom_storage_path = None
        inst.watermark_mode = "auto"
        inst.watermark_url = (
            brand_url(inst.id, "watermark", _artifact_sha(session, ctx.institution_id, inst.watermark_auto_storage_path))
            if inst.watermark_auto_storage_path else None
        )
        await session.commit()
        return await _profile_payload(session, inst, ctx)
