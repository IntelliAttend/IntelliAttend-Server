"""Transactional onboarding commit and one-time handover services.

Routers stay thin: these services own validation, canonical hashing, the
append-only snapshot, operational projection and lifecycle transitions. Domain
failures use typed exceptions so HTTP mapping happens only in the router.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.settings import set_setting
from app.core.tenancy.context import tenant_scope
from app.core.tenancy.repository import scope_select
from app.core.time import utc_now
from app.models.institution import Institution
from app.models.tenant_onboarding_record import TenantOnboardingRecord
from app.services.onboarding.canonical_hash import (
    canonical_onboarding_payload,
    compute_onboarding_payload_sha256,
)
from app.services.onboarding.gate_validator import (
    GateIssue,
    OnboardingGatesPayload,
    counter_projection,
    validate_all_gates,
)
from app.services.system.document_series_service import DocumentSeriesService
from app.services.tenant_lifecycle_service import transition


class OnboardingServiceError(Exception):
    """Base class for onboarding service failures."""


class GatesNotClearedError(OnboardingServiceError):
    def __init__(self, issues: tuple[GateIssue, ...]) -> None:
        self.issues = issues
        super().__init__("The five onboarding gates are not cleared")


class OnboardingNotLockedError(OnboardingServiceError):
    """Handover attempted before a locked onboarding snapshot exists."""


@dataclass(frozen=True, slots=True)
class OnboardingPublishResult:
    onboarding_record_id: str
    payload_sha256: str
    version: int
    status: str
    counters_seeded: tuple[str, ...]


class HandoverCredentialError(OnboardingServiceError):
    """Credential issuance failed; no partial handover row is written."""


@dataclass(frozen=True, slots=True)
class HandoverResult:
    already_handed_over: bool
    operator_user_id: str
    operator_email: str
    delivered_at: datetime
    payload_sha256_ref: str
    temporary_password: str | None

    def replay(self) -> dict[str, Any]:
        """One-time result: replay never re-emits the password."""
        return {
            "already_handed_over": True,
            "operator_email": self.operator_email,
            "delivered_at": self.delivered_at.isoformat(),
            "payload_sha256_ref": self.payload_sha256_ref,
        }


def _attestation_summary(payload: OnboardingGatesPayload) -> dict[str, Any]:
    """Non-secret, versioned summary of which gates were accepted."""
    return {
        "legal": {"status": "accepted", "pending": len(payload.legal.pending_exceptions) > 0},
        "compliance": {"status": "accepted", "dpa_accepted": payload.compliance.dpa_accepted},
        "financial": {"status": "accepted", "firms": len(payload.financial.firms)},
        "comms": {"status": "accepted", "domain_mode": payload.comms.domain.mode},
        "governance": {"status": "accepted",
                       "single_owner_attested": payload.governance.single_owner_attested},
    }


async def _next_version(
    session: AsyncSession, institution_id: str
) -> tuple[int, str | None]:
    rows = (
        await session.execute(
            select(TenantOnboardingRecord.id, TenantOnboardingRecord.version)
            .where(TenantOnboardingRecord.institution_id == institution_id)
            .order_by(TenantOnboardingRecord.version.desc())
        )
    ).all()
    if not rows:
        return 1, None
    return int(rows[0][1]) + 1, str(rows[0][0])


_ARCHETYPE_TO_INSTITUTION_TYPE: dict[str, str] = {
    "k12_school": "k12",
    "engineering_college": "college",
    "university": "university",
    "coaching_center": "coaching",
}


async def _project(
    session: AsyncSession, *, institution_id: str, payload: OnboardingGatesPayload,
    archetype: str, actor_id: str, state: str | None = None,
) -> tuple[str, ...]:
    from app.core.institution_identity import progression_rule_for

    projection = counter_projection(payload.financial)
    # Identity projection: the locked gates are the source of truth for who
    # the institution legally is, so publish writes those facts onto the
    # institution row itself (legal name, board, type, state, fiscal month).
    # Without this the tenant detail screen shows model defaults (type
    # "college", blank legal name/board) even though the gates were entered.
    inst = await session.get(Institution, institution_id)
    if inst is not None:
        inst.legal_name = payload.legal.legal_name
        inst.affiliation_board = payload.legal.govt_codes.board_name
        inst.affiliation_code = payload.legal.govt_codes.board_affiliation_no
        inst.fiscal_year_start_month = int(
            payload.financial.policies.fiscal_year_start_month
        )
        mapped_type = _ARCHETYPE_TO_INSTITUTION_TYPE.get(archetype)
        if mapped_type:
            inst.institution_type = mapped_type
        if state:
            inst.state = state
        inst.progression_rule = progression_rule_for(archetype)
    await set_setting("tenant_archetype", archetype, session=session, actor_id=actor_id)
    await set_setting(
        "progression_rule",
        progression_rule_for(archetype),
        session=session,
        actor_id=actor_id,
    )
    await set_setting(
        "fiscal_year_start_month", payload.financial.policies.fiscal_year_start_month,
        session=session, actor_id=actor_id,
    )
    await set_setting(
        "admission_number_prefix", projection["admission"][0],
        session=session, actor_id=actor_id,
    )
    await set_setting(
        "receipt_number_prefix", projection["fee_receipt"][0],
        session=session, actor_id=actor_id,
    )
    await set_setting(
        "certificate_number_prefix", projection["certificate"][0],
        session=session, actor_id=actor_id,
    )

    from app.core.scope import fiscal_year

    # Match the exact scope chain + fiscal key each issuing service uses, or a
    # second series row is created and numbers can collide.
    fiscal = fiscal_year(
        start_month=int(payload.financial.policies.fiscal_year_start_month)
    )
    fiscal_by_key = {
        "application": fiscal, "admission": fiscal,
        "fee_receipt": "", "certificate": "",
    }
    for key, (prefix, next_value) in projection.items():
        series = await DocumentSeriesService.ensure_series(
            series_key=key, scope_chain="institution", fiscal_key=fiscal_by_key[key],
            prefix=prefix, padding=6, session=session,
        )
        # Seed the paper-register watermark, but never rewind a live counter.
        if series.next_value < next_value:
            series.next_value = next_value
    return tuple(sorted(projection))


async def publish_onboarding(
    session: AsyncSession,
    *,
    institution_id: str,
    gates: OnboardingGatesPayload,
    archetype: str,
    state: str,
    today: date,
    mode: str = "new",
    prior_locked_sha256: str | None = None,
    reason: str,
    actor_id: str,
    actor_email: str | None,
) -> OnboardingPublishResult:
    """Validate, append the locked snapshot, project settings/counters, validate status."""
    from app.modules.platform.service import record_audit

    verdict = validate_all_gates(
        gates, archetype=archetype, state=state, today=today,
        mode=mode, prior_locked_sha256=prior_locked_sha256,
    )
    if not verdict.valid:
        raise GatesNotClearedError(verdict.issues)

    sha256 = compute_onboarding_payload_sha256(gates)
    canonical = canonical_onboarding_payload(gates)

    with tenant_scope(institution_id, role="super_admin", status="platform"):
        inst = await session.get(Institution, institution_id)
        if inst is None:
            raise OnboardingServiceError("Institution not found")

        version, supersedes_id = await _next_version(session, institution_id)
        record = TenantOnboardingRecord(
            id=f"onb_{uuid4().hex[:24]}",
            institution_id=institution_id,
            version=version,
            supersedes_id=supersedes_id,
            payload_json=canonical,
            payload_sha256=sha256,
            attestation_json=_attestation_summary(gates),
            created_at=utc_now(),
        )
        session.add(record)
        await session.flush()

        counters = await _project(
            session, institution_id=institution_id, payload=gates,
            archetype=archetype, actor_id=actor_id, state=state,
        )

        if inst.status == "provisioning":
            await transition(
                session, institution_id=institution_id, action="begin_configuration",
                actor_id=actor_id, actor_email=actor_email, reason=reason,
            )
        if inst.status == "configuring":
            await transition(
                session, institution_id=institution_id, action="begin_validation",
                actor_id=actor_id, actor_email=actor_email, reason=reason,
            )

        await record_audit(
            session, actor_id=actor_id, actor_email=actor_email,
            institution_id=institution_id, action="SETUP_PUBLISHED",
            detail={
                "payload_sha256": sha256,
                "version": version,
                "mode": mode,
                "counters": list(counters),
            },
        )

    return OnboardingPublishResult(
        onboarding_record_id=record.id, payload_sha256=sha256,
        version=version, status=str(inst.status), counters_seeded=counters,
    )


# Handover never grants paid modules; Super Admin explicitly controls switches.
_HANDOVER_MODULES: tuple[str, ...] = ("admin_console",)


async def handover_onboarding(
    session: AsyncSession,
    *,
    institution_id: str,
    operator_name: str,
    operator_email: str | None,
    actor_id: str,
    actor_email: str | None,
    reason: str = "Onboarding handover complete",
) -> HandoverResult:
    """One-time credential release against a locked v1 snapshot.

    The institution row is locked before the handover check and credential
    issuance so concurrent calls cannot orphan a Firebase user. Replay returns
    the original metadata and never re-emits a password.
    """
    from firebase_admin import auth as firebase_auth

    from app.core.config import settings
    from app.core.tenancy.host import tenant_hostname
    from app.models.institution_module import InstitutionModule
    from app.models.institution_role import UserRole
    from app.models.tenant_handover import TenantHandover
    from app.models.user import User
    from app.modules.platform.service import record_audit
    from app.services.admin.board_admin_service import BoardAdminService

    stmt = select(Institution).where(Institution.id == institution_id)
    if session.get_bind().dialect.name == "postgresql":
        stmt = stmt.with_for_update()
    inst = (await session.execute(stmt)).scalar_one_or_none()
    if inst is None:
        raise OnboardingServiceError("Institution not found")

    existing = (
        await session.execute(
            select(TenantHandover).where(TenantHandover.institution_id == institution_id)
        )
    ).scalar_one_or_none()
    if existing is not None:
        return HandoverResult(
            already_handed_over=True,
            operator_user_id=existing.operator_user_id,
            operator_email=existing.operator_email,
            delivered_at=existing.delivered_at,
            payload_sha256_ref=existing.payload_sha256_ref,
            temporary_password=None,
        )

    snapshot = (
        await session.execute(
            select(TenantOnboardingRecord)
            .where(TenantOnboardingRecord.institution_id == institution_id)
            .order_by(TenantOnboardingRecord.version.desc())
        )
    ).scalars().first()
    if snapshot is None:
        raise OnboardingNotLockedError("No locked onboarding snapshot exists")
    if not str(snapshot.payload_sha256 or ""):
        raise OnboardingNotLockedError("Locked snapshot has no payload digest")
    if snapshot.attestation_json.get("comms", {}).get("status") != "accepted":
        raise OnboardingNotLockedError("Gate 4 comms attestation is not locked")

    with tenant_scope(institution_id, role="super_admin", status="platform"):
        domain = getattr(settings, "STAFF_EMAIL_DOMAIN", None) or tenant_hostname(inst.slug)
        local = (operator_email or f"{inst.slug}.{operator_name.strip().lower().replace(' ', '.')}")
        address = operator_email or f"{local}@{domain}"
        found = (
            await session.execute(
                scope_select(select(User).where(User.email == address), User)
            )
        ).scalar_one_or_none()
        if found is not None:
            raise OnboardingServiceError("Operator email already exists")

        temp_password = BoardAdminService._generate_temp_password()
        fb_user = firebase_auth.create_user(
            email=address, password=temp_password, display_name=operator_name,
        )
        if not BoardAdminService._verify_firebase_credentials(address, temp_password):
            raise HandoverCredentialError("Credential verification failed")

        user_id = f"usr_{uuid4().hex[:16]}"
        session.add(User(
            id=user_id, institution_id=institution_id, email=address, name=operator_name,
            role="admin", firebase_uid=fb_user.uid, auth_status="active", is_active=True,
        ))
        session.add(UserRole(
            id=f"ur_{uuid4().hex[:16]}", institution_id=institution_id,
            user_id=user_id, role_key="admin", scope_type=None, scope_id=None,
            granted_by=actor_id,
        ))
        enabled = set(
            (await session.execute(
                select(InstitutionModule.module_code)
                .where(InstitutionModule.institution_id == institution_id)
            )).scalars().all()
        )
        for code in _HANDOVER_MODULES:
            if code not in enabled:
                session.add(InstitutionModule(
                    institution_id=institution_id, module_code=code,
                    enabled=True, activated_at=utc_now(),
                ))

        handover = TenantHandover(
            id=f"th_{uuid4().hex[:24]}",
            institution_id=institution_id,
            operator_user_id=user_id,
            firebase_uid=fb_user.uid,
            operator_email=address,
            onboarding_record_id=snapshot.id,
            payload_sha256_ref=snapshot.payload_sha256,
            handed_over_by=actor_id,
            delivered_at=utc_now(),
        )
        session.add(handover)
        await session.flush()

        if inst.status == "validating":
            await transition(
                session, institution_id=institution_id, action="handover",
                actor_id=actor_id, actor_email=actor_email, reason=reason,
            )
        await record_audit(
            session, actor_id=actor_id, actor_email=actor_email,
            institution_id=institution_id, action="HANDOVER_COMPLETE",
            detail={"payload_sha256": snapshot.payload_sha256, "user_id": user_id},
        )

    return HandoverResult(
        already_handed_over=False,
        operator_user_id=user_id,
        operator_email=address,
        delivered_at=handover.delivered_at,
        payload_sha256_ref=snapshot.payload_sha256,
        temporary_password=temp_password,
    )
