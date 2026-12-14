"""Pending statutory exceptions allow handover but block `activate`."""

from __future__ import annotations

import pytest

from app.models.institution import Institution
from app.models.tenant_onboarding_record import TenantOnboardingRecord
from app.services.tenant_lifecycle_service import ReadinessNotMetError, transition
from app.services.tenant_readiness import evaluate


async def _tenant(session, slug: str, *, pending: bool | None) -> Institution:
    row = Institution(
        id=slug, name="Tenant", slug=slug, status="validating",
        timezone="Asia/Kolkata", isolation_mode="pool", legal_name="", display_name="",
        country="IN", fiscal_year_start_month=4, progression_rule="annual_grade",
        entitlement_version=1,
    )
    session.add(row)
    if pending is not None:
        session.add(TenantOnboardingRecord(
            id=f"onb-{slug}", institution_id=slug, version=1,
            payload_json={}, payload_sha256="a" * 64,
            attestation_json={"legal": {"status": "accepted", "pending": pending}},
        ))
    await session.flush()
    return row


@pytest.mark.asyncio
async def test_pending_exception_blocks_activate(db_session):
    inst = await _tenant(db_session, "pending-blocks", pending=True)
    verdict = await evaluate(db_session, inst.id)
    step = next(s for s in verdict.steps if s.key == "statutory_pending")
    assert step.passed is False
    assert step in verdict.blockers
    with pytest.raises(ReadinessNotMetError):
        await transition(
            db_session, institution_id=inst.id, action="activate", actor_id="operator"
        )


@pytest.mark.asyncio
async def test_resolved_exception_passes_the_step(db_session):
    inst = await _tenant(db_session, "pending-resolved", pending=False)
    verdict = await evaluate(db_session, inst.id)
    step = next(s for s in verdict.steps if s.key == "statutory_pending")
    assert step.passed is True


@pytest.mark.asyncio
async def test_legacy_tenant_without_snapshot_is_unaffected(db_session):
    inst = await _tenant(db_session, "pending-legacy", pending=None)
    verdict = await evaluate(db_session, inst.id)
    step = next(s for s in verdict.steps if s.key == "statutory_pending")
    assert step.passed is True
