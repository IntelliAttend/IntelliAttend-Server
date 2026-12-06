"""Publish projects runtime settings only; legal facts stay in the snapshot."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app.models.institution import Institution
from app.models.institution_setting import InstitutionSetting
from app.services.onboarding.onboarding_service import publish_onboarding
from tests.onboarding.test_publish import TODAY, TODAY as _TODAY, _gates

RUNTIME_KEYS = {
    "tenant_archetype", "working_days", "fiscal_year_start_month",
    "student_email_domain", "admission_number_prefix", "receipt_number_prefix",
    "certificate_number_prefix",
}
LEGAL_KEYS = {"pan", "gstin", "udise_plus", "aishe_code", "dpa_accepted", "grievance_officer"}


async def _tenant(session, slug: str) -> Institution:
    row = Institution(
        id=slug, name="Tenant", slug=slug, status="provisioning",
        timezone="Asia/Kolkata", isolation_mode="pool", legal_name="", display_name="",
        country="IN", fiscal_year_start_month=4, progression_rule="annual_grade",
        entitlement_version=1,
    )
    session.add(row)
    await session.flush()
    return row


@pytest.mark.asyncio
async def test_publish_projects_only_runtime_settings(db_session):
    inst = await _tenant(db_session, "projection-ok")
    await publish_onboarding(
        db_session, institution_id=inst.id, gates=_gates(), archetype="k12_school",
        state="Telangana", today=TODAY, reason="projection test",
        actor_id="operator", actor_email=None,
    )
    stored = {
        row.key for row in (await db_session.execute(
            select(InstitutionSetting).where(InstitutionSetting.institution_id == inst.id)
        )).scalars().all()
    }
    assert stored <= RUNTIME_KEYS
    assert not stored & LEGAL_KEYS


def test_locked_settings_leave_operational_preferences_editable():
    from pathlib import Path

    from app.modules.institution_settings.router import LOCKED_AFTER_HANDOVER

    assert {
        "fiscal_year_start_month", "admission_number_prefix",
        "receipt_number_prefix", "certificate_number_prefix",
    } <= LOCKED_AFTER_HANDOVER
    assert not LOCKED_AFTER_HANDOVER & {"working_days", "label_department", "label_program"}
    source = (
        Path(__file__).resolve().parents[2]
        / "app" / "modules" / "institution_settings" / "router.py"
    ).read_text(encoding="utf-8")
    assert '"error_code": "SETTING_LOCKED"' in source
