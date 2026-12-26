"""Starter-kit seeding clears structure/time/timetable readiness steps."""

from __future__ import annotations

import pytest
from sqlalchemy import func, select

from app.models.department import Department, Program, Section
from app.models.enrollment import TimetableSlot
from app.models.institution import Institution
from app.models.user import User
from app.modules.platform import service
from app.services.tenant_readiness import evaluate


async def _tenant(session, slug: str) -> Institution:
    row = Institution(
        id=slug, name="Tenant", slug=slug, status="validating",
        timezone="Asia/Kolkata", isolation_mode="pool", legal_name="", display_name="",
        country="IN", fiscal_year_start_month=4, progression_rule="annual_grade",
        entitlement_version=1,
    )
    session.add(row)
    await session.flush()
    return row


async def _staff(session, tenant: str) -> User:
    user = User(
        id=f"usr-{tenant}", institution_id=tenant, name="Admin",
        email=f"admin@{tenant}.edu", role="admin", auth_status="active",
        is_active=True, firebase_uid=f"fb-{tenant}",
    )
    session.add(user)
    await session.flush()
    return user


@pytest.mark.asyncio
async def test_starter_kit_seeds_and_is_idempotent(db_session):
    await _tenant(db_session, "starter-a")
    await _staff(db_session, "starter-a")

    out = await service.seed_starter_kit(
        db_session, institution_id="starter-a", actor_id="operator", actor_email=None,
    )
    created = out["created"]
    assert created["department_id"] and created["program_id"]
    assert created["section_id"] and created["term_id"] and created["course_code"]

    # Readiness: structure/time/timetable now pass; smoke still honestly fails.
    gate = await evaluate(db_session, "starter-a")
    by_key = {s.key: s for s in gate.steps}
    assert by_key["structure"].passed, by_key["structure"].detail
    assert by_key["time"].passed, by_key["time"].detail
    assert by_key["timetable"].passed, by_key["timetable"].detail
    assert not by_key["smoke"].passed, "people must never be fabricated"

    counts_before = {
        "dept": await db_session.scalar(select(func.count(Department.id))),
        "prog": await db_session.scalar(select(func.count(Program.id))),
        "sec": await db_session.scalar(select(func.count(Section.id))),
        "slot": await db_session.scalar(select(func.count(TimetableSlot.id))),
    }
    again = await service.seed_starter_kit(
        db_session, institution_id="starter-a", actor_id="operator", actor_email=None,
    )
    assert again["created"] == {}
    counts_after = {
        "dept": await db_session.scalar(select(func.count(Department.id))),
        "prog": await db_session.scalar(select(func.count(Program.id))),
        "sec": await db_session.scalar(select(func.count(Section.id))),
        "slot": await db_session.scalar(select(func.count(TimetableSlot.id))),
    }
    assert counts_after == counts_before


@pytest.mark.asyncio
async def test_starter_kit_without_staff_skips_slot(db_session):
    await _tenant(db_session, "starter-b")

    out = await service.seed_starter_kit(
        db_session, institution_id="starter-b", actor_id="operator", actor_email=None,
    )
    assert out["created"]["slot_skipped"] == "no_staff_user"
    gate = await evaluate(db_session, "starter-b")
    by_key = {s.key: s for s in gate.steps}
    assert by_key["structure"].passed
    assert by_key["time"].passed
    assert not by_key["timetable"].passed
