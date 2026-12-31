"""Phase 2 Group Executive Overview & read-only org engine regressions."""

from __future__ import annotations

import importlib.util
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.tenancy.org_session import OrgAuthContext, org_read_session

ORG_A = "org_shantiniketan"
ORG_B = "org_sdr"
INST_CBSE = "inst-cbse"
INST_PRIMARY = "inst-primary"
INST_CENTRAL = "inst-central"
INST_SDR = "inst-sdr"
TODAY = date.today()


@pytest.fixture
async def db_factory(tmp_path):
    import app.models  # noqa: F401
    from app.models.base import Base

    engine = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path / 'org_phase2.db'}",
        connect_args={"check_same_thread": False},
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    yield factory
    await engine.dispose()


async def _seed(db_factory):
    from app.models.accounts import Account, AccountHead, Voucher, VoucherLine
    from app.models.admission import Admission
    from app.models.attendance_session import AttendanceRecord, AttendanceSession
    from app.models.department import Course, Section
    from app.models.employee import Employee
    from app.models.enrollment import Enrollment
    from app.models.fee import FeeReceipt
    from app.models.institution import Institution
    from app.models.organization import Organization
    from app.models.organization_domain import OrganizationDomain
    from app.models.organization_member import OrganizationMember
    from app.models.student_profile import StudentProfile
    from app.models.user import User

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    async with db_factory() as s:
        s.add_all([
            Organization(id=ORG_A, name="Shantiniketan Group", slug="shantiniketan"),
            Organization(id=ORG_B, name="SDR Group", slug="sdr"),
            OrganizationDomain(id="od-a", organization_id=ORG_A,
                               domain="shantiniketan.intelliattend.app", is_primary=True),
        ])
        s.add_all([
            Institution(id=INST_CBSE, organization_id=ORG_A, unit_type="academic",
                        institution_type="college", name="CBSE Wing", slug="cbse",
                        timezone="Asia/Kolkata", status="active"),
            Institution(id=INST_PRIMARY, organization_id=ORG_A, unit_type="academic",
                        institution_type="k12", name="Primary Wing", slug="primary",
                        timezone="Asia/Kolkata", status="active"),
            Institution(id=INST_CENTRAL, organization_id=ORG_A, unit_type="central",
                        institution_type="central", name="Head Office", slug="central",
                        timezone="Asia/Kolkata", status="active"),
            Institution(id=INST_SDR, organization_id=ORG_B, unit_type="academic",
                        institution_type="k12", name="SDR Main", slug="sdr-main",
                        timezone="Asia/Kolkata", status="active"),
        ])
        s.add_all([
            OrganizationMember(id="om-chair", organization_id=ORG_A, email="chair@shantiniketan.edu",
                               firebase_uid="uid-chair", org_role="org_owner", status="active"),
            OrganizationMember(id="om-fin", organization_id=ORG_A, email="cfo@shantiniketan.edu",
                               firebase_uid="uid-fin", org_role="org_finance_viewer", status="active"),
            OrganizationMember(id="om-out", organization_id=ORG_B, email="chair@sdr.edu",
                               firebase_uid="uid-out", org_role="org_owner", status="active"),
        ])
        s.add_all([
            User(id="u-stu-1", institution_id=INST_CBSE, email="s1@test.edu", name="S1",
                 role="student", firebase_uid="uid-s1", auth_status="active", is_active=True),
            User(id="u-stu-2", institution_id=INST_CBSE, email="s2@test.edu", name="S2",
                 role="student", firebase_uid="uid-s2", auth_status="active", is_active=True),
            User(id="u-stu-3", institution_id=INST_PRIMARY, email="s3@test.edu", name="S3",
                 role="student", firebase_uid="uid-s3", auth_status="active", is_active=True),
            User(id="u-emp-1", institution_id=INST_CENTRAL, email="watch@test.edu", name="W",
                 role="watchman", firebase_uid="uid-w", auth_status="active", is_active=True),
            User(id="u-emp-2", institution_id=INST_CBSE, email="e2@test.edu", name="E2",
                 role="faculty", firebase_uid="uid-e2", auth_status="active", is_active=True),
            User(id="u-sdr", institution_id=INST_SDR, email="sdr@test.edu", name="SDR",
                 role="student", firebase_uid="uid-sdr", auth_status="active", is_active=True),
        ])
        s.add_all([
            Course(code="CSE101", institution_id=INST_CBSE, name="CSE101"),
            Section(id="sec-1", institution_id=INST_CBSE, name="CSE-A",
                    academic_year="2026-27", semester="1"),
            Section(id="sec-2", institution_id=INST_PRIMARY, name="P-A",
                    academic_year="2026-27", semester="1"),
        ])
        s.add_all([
            StudentProfile(id=1, institution_id=INST_CBSE, user_id="u-stu-1", roll_number="C1"),
            StudentProfile(id=2, institution_id=INST_CBSE, user_id="u-stu-2", roll_number="C2"),
            StudentProfile(id=3, institution_id=INST_PRIMARY, user_id="u-stu-3", roll_number="P1"),
            StudentProfile(id=4, institution_id=INST_SDR, user_id="u-sdr", roll_number="S1"),
            Employee(id="emp-central", institution_id=INST_CENTRAL, employee_code="W1",
                     first_name="W", display_name="Watchman", mobile_number="9999999999", is_active=True),
            Employee(id="emp-cbse", institution_id=INST_CBSE, employee_code="F1",
                     first_name="F", display_name="Faculty", mobile_number="8888888888", is_active=True),
            Enrollment(id=1, institution_id=INST_CBSE, student_id="u-stu-1", course_code="CSE101",
                       section_id="sec-1", academic_year="2026-27", semester="1", status="active"),
            Enrollment(id=2, institution_id=INST_PRIMARY, student_id="u-stu-3",
                       section_id="sec-2", academic_year="2026-27", semester="1", status="active"),
        ])
        s.add_all([
            AttendanceSession(id="sess-1", institution_id=INST_CBSE, course_code="CSE101",
                              section_id="sec-1", faculty_id="u-emp-2", status="completed",
                              started_at=now, created_at=now),
            AttendanceRecord(id=1, institution_id=INST_CBSE, session_id="sess-1",
                             student_id="u-stu-1", status="present", scanned_at=now),
            AttendanceRecord(id=2, institution_id=INST_CBSE, session_id="sess-1",
                             student_id="u-stu-2", status="absent", scanned_at=now),
        ])
        s.add_all([
            FeeReceipt(id="r-cbse", institution_id=INST_CBSE, student_id="u-stu-1",
                       number="R1", amount=Decimal("1000.00"), received_at=now),
            FeeReceipt(id="r-cancelled", institution_id=INST_CBSE, student_id="u-stu-2",
                       number="R2", amount=Decimal("9999.00"), received_at=now, cancelled_at=now),
            FeeReceipt(id="r-primary", institution_id=INST_PRIMARY, student_id="u-stu-3",
                       number="R3", amount=Decimal("500.00"), received_at=now),
        ])
        s.add_all([
            AccountHead(id="ah-exp", institution_id=INST_CENTRAL, code="EXP", name="Expense",
                        category="EXPENSE", nature="DEBIT"),
            Account(id="acct-exp", institution_id=INST_CENTRAL, head_id="ah-exp", code="CASH", name="Cash"),
            Voucher(id="v-central", institution_id=INST_CENTRAL, voucher_no="V1",
                    voucher_date=TODAY, voucher_type="PAYMENT", status="POSTED",
                    total_debit=Decimal("400.00"), total_credit=Decimal("400.00")),
            VoucherLine(id="vl-central", institution_id=INST_CENTRAL, voucher_id="v-central",
                        account_id="acct-exp", head_id="ah-exp", debit=Decimal("400.00"), credit=Decimal("0")),
        ])
        s.add_all([
            Admission(id="adm-1", institution_id=INST_CBSE, application_no="A1",
                      student_name="A1", state="student", created_at=now),
            Admission(id="adm-2", institution_id=INST_PRIMARY, application_no="A2",
                      student_name="A2", state="approved", created_at=now),
            Admission(id="adm-cancel", institution_id=INST_CBSE, application_no="A3",
                      student_name="A3", state="cancelled", created_at=now),
        ])
        await s.commit()


def _org_client(factory, uid: str, email: str):
    import importlib

    import app.core.database as database
    import app.core.tenancy.org_session as org_session
    import app.repositories.base_repository as base_repo
    from app.modules.me.router import router as me_router
    from app.modules.platform.router import router as platform_router

    org_router = importlib.import_module("app.modules.org.router")

    app = FastAPI()
    app.include_router(org_router.router)
    app.include_router(me_router)
    app.include_router(platform_router)

    async def _verify(_token):
        return {"uid": uid, "email": email}

    patches = [
        patch("app.core.authorization._verify_firebase_token", _verify),
        patch.object(database, "get_session_factory", lambda: factory),
        patch.object(base_repo, "get_session_factory", lambda: factory),
    ]
    # org_session / org_router / me_router / platform_router import
    # get_session_factory inside function bodies from app.core.database.
    for p in patches:
        p.start()
    return TestClient(app), patches


def _h(host: str = "shantiniketan.intelliattend.app") -> dict[str, str]:
    return {"Authorization": "Bearer test", "Host": host}


# ── 1. org_read_session isolation ──────────────────────────────────────


async def test_org_read_session_isolates_foreign_institution(db_factory):
    from app.models.user import User

    await _seed(db_factory)
    client, patches = _org_client(db_factory, "uid-chair", "chair@shantiniketan.edu")
    try:
        r = client.get("/api/v1/org/overview/summary", headers=_h())
        assert r.status_code == 200, r.text
        ids = {u["id"] for u in r.json()["units"]}
        assert ids == {INST_CBSE, INST_PRIMARY, INST_CENTRAL}
        assert INST_SDR not in ids
        assert r.json()["totals"]["active_students"] == 3
        assert r.json()["totals"]["active_employees"] == 2

        r = client.get(
            "/api/v1/org/overview/summary",
            params={"institution_ids": f"{INST_CBSE},{INST_SDR}"},
            headers=_h(),
        )
        assert r.status_code == 403
        assert r.json()["detail"]["error_code"] == "TENANT_MISMATCH"

        # Other org's Chairman sees only their own org's institutions.
        other, other_patches = _org_client(db_factory, "uid-out", "chair@sdr.edu")
        try:
            r = other.get("/api/v1/org/overview/summary", headers=_h("sdr.intelliattend.app"))
            assert r.status_code == 200, r.text
            assert {u["id"] for u in r.json()["units"]} == {INST_SDR}
            r = other.get("/api/v1/org/overview/summary",
                          params={"institution_ids": INST_CBSE}, headers=_h("sdr.intelliattend.app"))
            assert r.status_code == 403
            assert r.json()["detail"]["error_code"] == "TENANT_MISMATCH"
        finally:
            for p in reversed(other_patches):
                p.stop()
    finally:
        for p in reversed(patches):
            p.stop()


# ── 2. org_finance_viewer ──────────────────────────────────────────────


async def test_org_finance_viewer_reads_group_views_and_is_denied_writes(db_factory):
    await _seed(db_factory)
    client, patches = _org_client(db_factory, "uid-fin", "cfo@shantiniketan.edu")
    try:
        for path in (
            "/api/v1/org/overview/summary",
            "/api/v1/org/overview/attendance",
            "/api/v1/org/overview/finance",
            "/api/v1/org/overview/admissions",
            "/api/v1/org/cost-allocations",
        ):
            r = client.get(path, headers=_h())
            assert r.status_code == 200, (path, r.text)

        me = client.get("/api/v1/me/context", headers=_h())
        assert me.status_code == 200, me.text
        assert me.json()["organization"]["org_role"] == "org_finance_viewer"
        assert me.json()["active_institution_id"] is None

        r = client.post("/api/v1/org/cost-allocations", json={
            "source_institution_id": INST_CENTRAL, "target_institution_id": INST_CBSE,
            "allocation_method": "equal_split", "effective_from": TODAY.isoformat(),
        }, headers=_h())
        assert r.status_code == 403

        # Operational single-unit endpoint remains denied (no users row).
        assert client.get("/api/v1/me/capabilities", headers=_h()).status_code == 403
    finally:
        for p in reversed(patches):
            p.stop()


# ── 3. Finance & P&L math (all 3 methods + reconciliation) ─────────────


async def test_finance_pnl_allocation_methods_and_reconciliation(db_factory):
    from app.models.org_cost_allocation import OrgCostAllocation

    await _seed(db_factory)
    async with db_factory() as s:
        s.add_all([
            OrgCostAllocation(id="rule-fixed", organization_id=ORG_A,
                              source_institution_id=INST_CENTRAL, target_institution_id=INST_CBSE,
                              cost_category="all", allocation_method="fixed_percent",
                              weight_percent=Decimal("75.00"), effective_from=TODAY - timedelta(days=1)),
            OrgCostAllocation(id="rule-equal", organization_id=ORG_A,
                              source_institution_id=INST_CENTRAL, target_institution_id=INST_PRIMARY,
                              cost_category="utilities", allocation_method="equal_split",
                              effective_from=TODAY - timedelta(days=1)),
        ])
        await s.commit()

    client, patches = _org_client(db_factory, "uid-chair", "chair@shantiniketan.edu")
    try:
        r = client.get("/api/v1/org/overview/finance", headers=_h())
        assert r.status_code == 200, r.text
        data = r.json()
        by_id = {u["id"]: u for u in data["units"]}
        # cancelled fee receipt (9999) excluded: CBSE revenue is 1000 only
        assert by_id[INST_CBSE]["direct_revenue"] == 1000.0
        assert by_id[INST_CENTRAL]["direct_expense"] == 400.0
        # fixed_percent 75% of 400 = 300; equal_split utilities=400 / 1 target = 400
        assert by_id[INST_CBSE]["allocated_overhead_in"] == 300.0
        assert by_id[INST_PRIMARY]["allocated_overhead_in"] == 400.0
        assert by_id[INST_CENTRAL]["allocated_overhead_out"] == 700.0
        assert data["org_totals"]["unallocated_central_expense"] == 0.0
        assert sum(u["net_surplus"] for u in data["units"]) == pytest.approx(
            data["org_totals"]["net_surplus"]
        )
        assert data["org_totals"]["net_surplus"] == pytest.approx(
            data["org_totals"]["direct_revenue"] - data["org_totals"]["direct_expense"]
        )

        # headcount_proportional with a zero-student target: no ZeroDivisionError
        async with db_factory() as s:
            s.add(OrgCostAllocation(id="rule-hc", organization_id=ORG_A,
                                    source_institution_id=INST_CBSE, target_institution_id=INST_PRIMARY,
                                    cost_category="admin", allocation_method="headcount_proportional",
                                    effective_from=TODAY - timedelta(days=1)))
            s.add(OrgCostAllocation(id="rule-hc0", organization_id=ORG_A,
                                    source_institution_id=INST_CBSE, target_institution_id=INST_CENTRAL,
                                    cost_category="admin", allocation_method="headcount_proportional",
                                    effective_from=TODAY - timedelta(days=1)))
            await s.commit()
        r = client.get("/api/v1/org/overview/finance", headers=_h())
        assert r.status_code == 200
        assert sum(u["net_surplus"] for u in r.json()["units"]) == pytest.approx(
            r.json()["org_totals"]["net_surplus"]
        )
    finally:
        for p in reversed(patches):
            p.stop()


# ── 4. Cost allocation CRUD validation ────────────────────────────────


async def test_cost_allocation_validation(db_factory):
    await _seed(db_factory)
    client, patches = _org_client(db_factory, "uid-chair", "chair@shantiniketan.edu")
    try:
        h = _h()
        base = {"source_institution_id": INST_CENTRAL, "target_institution_id": INST_CBSE,
                "allocation_method": "fixed_percent", "effective_from": TODAY.isoformat()}
        r = client.post("/api/v1/org/cost-allocations",
                        json={**base, "weight_percent": 40}, headers=h)
        assert r.status_code == 201, r.text
        rule_id = r.json()["id"]
        assert len(client.get("/api/v1/org/cost-allocations", headers=h).json()) == 1

        # same source/category second rule exceeding 100% → 409
        r = client.post("/api/v1/org/cost-allocations",
                        json={**base, "target_institution_id": INST_PRIMARY, "weight_percent": 70}, headers=h)
        assert r.status_code == 409
        assert r.json()["detail"]["error_code"] == "FIXED_PERCENT_EXCEEDS_100"

        # cross-org target → 403
        r = client.post("/api/v1/org/cost-allocations",
                        json={**base, "target_institution_id": INST_SDR, "weight_percent": 10}, headers=h)
        assert r.status_code == 403
        assert r.json()["detail"]["error_code"] == "TENANT_MISMATCH"

        # source == target → 422
        r = client.post("/api/v1/org/cost-allocations",
                        json={**base, "target_institution_id": INST_CENTRAL, "weight_percent": 10}, headers=h)
        assert r.status_code == 422

        assert client.patch(f"/api/v1/org/cost-allocations/{rule_id}", json={"is_active": False}, headers=h).status_code == 200
        assert client.delete(f"/api/v1/org/cost-allocations/{rule_id}", headers=h).status_code == 200
    finally:
        for p in reversed(patches):
            p.stop()


# ── 5. Migration truth ────────────────────────────────────────────────


def test_phase2_migration_head_and_no_rls_changes():
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    script = ScriptDirectory.from_config(Config(str(Path(__file__).resolve().parents[2] / "alembic.ini")))
    assert script.get_current_head() == "qa0130_plane_separation_no_platform_roles_in_tenant"
    path = Path(__file__).resolve().parents[2] / "alembic" / "versions" / "qa0118_org_cost_allocations.py"
    spec = importlib.util.spec_from_file_location("qa0118_org_cost_allocations", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.down_revision == "qa0117_org_shell"
    src = path.read_text(encoding="utf-8")
    assert "DROP POLICY" not in src and "CREATE POLICY" not in src
    assert "SET LOCAL TRANSACTION READ ONLY" not in src


async def test_approved_and_paid_refunds_reduce_direct_revenue_and_net_surplus(db_factory):
    from datetime import datetime, timezone

    from app.models.fee import FeeReceipt, FeeRefund

    await _seed(db_factory)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    async with db_factory() as s:
        s.add_all([
            FeeReceipt(id="r-gross", institution_id=INST_CBSE, student_id="u-cbse",
                       number="RG", amount=Decimal("1500.00"), received_at=now),
            FeeRefund(id="ref-approved", institution_id=INST_CBSE, student_id="u-cbse",
                      receipt_id="r-gross", amount=Decimal("200.00"),
                      status="approved", requested_at=now, updated_at=now, created_at=now),
            FeeRefund(id="ref-paid", institution_id=INST_CBSE, student_id="u-cbse",
                      receipt_id="r-gross", amount=Decimal("100.00"),
                      status="paid", requested_at=now, paid_at=now, updated_at=now, created_at=now),
            FeeRefund(id="ref-pending", institution_id=INST_CBSE, student_id="u-cbse",
                      receipt_id="r-gross", amount=Decimal("500.00"),
                      status="requested", requested_at=now, updated_at=now, created_at=now),
            FeeRefund(id="ref-rejected", institution_id=INST_CBSE, student_id="u-cbse",
                      receipt_id="r-gross", amount=Decimal("400.00"),
                      status="rejected", requested_at=now, updated_at=now, created_at=now),
        ])
        await s.commit()

    client, patches = _org_client(db_factory, "uid-chair", "chair@shantiniketan.edu")
    try:
        h = _h()
        summary = client.get("/api/v1/org/overview/summary", headers=h)
        assert summary.status_code == 200, summary.text
        assert summary.json()["totals"]["gross_revenue"] == 3000.0  # 1000 + 500 + 1500
        assert summary.json()["totals"]["refunds_total"] == 300.0
        assert summary.json()["totals"]["direct_revenue"] == 2700.0

        finance = client.get("/api/v1/org/overview/finance", headers=h)
        assert finance.status_code == 200, finance.text
        fd = finance.json()
        assert fd["org_totals"]["gross_revenue"] == 3000.0
        assert fd["org_totals"]["refunds_total"] == 300.0
        assert fd["org_totals"]["direct_revenue"] == 2700.0
        assert fd["org_totals"]["direct_expense"] == 400.0
        assert fd["org_totals"]["net_surplus"] == 2300.0
        assert sum(u["net_surplus"] for u in fd["units"]) == pytest.approx(2300.0)
        assert fd["org_totals"]["net_surplus"] == pytest.approx(
            fd["org_totals"]["direct_revenue"] - fd["org_totals"]["direct_expense"]
        )
        cbse = next(u for u in fd["units"] if u["id"] == INST_CBSE)
        assert cbse["refunds_total"] == 300.0
        assert cbse["gross_revenue"] == 2500.0
        assert cbse["direct_revenue"] == 2200.0
    finally:
        for p in reversed(patches):
            p.stop()
