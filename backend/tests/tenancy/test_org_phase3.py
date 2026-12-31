"""Phase 3 Shared Services Bridge, P&L math fix & inter-unit settlement tests."""

from __future__ import annotations

import importlib
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.tenancy.shared_services import (
    get_authorized_consumer_ids,
    is_authorized_shared_consumer,
    resolve_shared_student,
)

ORG_A = "org_shantiniketan"
ORG_B = "org_other"
INST_PRIMARY = "inst-primary"
INST_STATE = "inst-state"
INST_IITJEE = "inst-iitjee"
INST_CENTRAL = "inst-central"
INST_OTHER = "inst-other"
TODAY = date.today()


@pytest.fixture
async def db_factory(tmp_path):
    import app.models  # noqa: F401
    from app.models.base import Base

    engine = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path / 'org_phase3.db'}",
        connect_args={"check_same_thread": False},
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    yield factory
    await engine.dispose()


async def _seed(db_factory):
    from app.models.academic_term import AcademicTerm
    from app.models.admission import Admission
    from app.models.department import Course, Section
    from app.models.fee import FeeFirm, FeeHead
    from app.models.hostel import (
        Hostel, HostelAllocation, HostelBlock, HostelFloor, HostelRoom,
        HostelSeat, RoomCategory,
    )
    from app.models.institution import Institution
    from app.models.org_shared_service import OrgSharedService
    from app.models.organization import Organization
    from app.models.organization_domain import OrganizationDomain
    from app.models.organization_member import OrganizationMember
    from app.models.student_profile import StudentProfile
    from app.models.transport import BusDevice, BusTrip
    from app.models.user import User

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    async with db_factory() as s:
        s.add_all([
            Organization(id=ORG_A, name="Shantiniketan Group", slug="shantiniketan"),
            Organization(id=ORG_B, name="Other Group", slug="other-group"),
            OrganizationDomain(id="od-a", organization_id=ORG_A,
                               domain="shantiniketan.intelliattend.app", is_primary=True),
        ])
        s.add_all([
            Institution(id=INST_PRIMARY, organization_id=ORG_A, unit_type="academic",
                        institution_type="k12", name="Primary", slug="primary",
                        timezone="Asia/Kolkata", status="active"),
            Institution(id=INST_STATE, organization_id=ORG_A, unit_type="academic",
                        institution_type="k12", name="State", slug="state",
                        timezone="Asia/Kolkata", status="active"),
            Institution(id=INST_IITJEE, organization_id=ORG_A, unit_type="academic",
                        institution_type="college", name="IIT-JEE", slug="iitjee",
                        timezone="Asia/Kolkata", status="active"),
            Institution(id=INST_CENTRAL, organization_id=ORG_A, unit_type="central",
                        institution_type="central", name="Central Services", slug="central",
                        timezone="Asia/Kolkata", status="active"),
            Institution(id=INST_OTHER, organization_id=ORG_B, unit_type="academic",
                        institution_type="k12", name="Other School", slug="other",
                        timezone="Asia/Kolkata", status="active"),
        ])
        s.add_all([
            OrganizationMember(id="om-chair", organization_id=ORG_A,
                               email="chair@shantiniketan.edu", firebase_uid="uid-chair",
                               org_role="org_owner", status="active"),
            OrganizationMember(id="om-fin", organization_id=ORG_A,
                               email="cfo@shantiniketan.edu", firebase_uid="uid-fin",
                               org_role="org_finance_viewer", status="active"),
        ])
        s.add_all([
            User(id="u-pri", institution_id=INST_PRIMARY, email="pri@test.edu", name="Primary Kid",
                 role="student", firebase_uid="uid-pri", auth_status="active", is_active=True),
            User(id="u-state", institution_id=INST_STATE, email="state@test.edu", name="State Kid",
                 role="student", firebase_uid="uid-state", auth_status="active", is_active=True),
            User(id="u-iit", institution_id=INST_IITJEE, email="iit@test.edu", name="IIT Kid",
                 role="student", firebase_uid="uid-iit", auth_status="active", is_active=True),
            User(id="u-other", institution_id=INST_OTHER, email="other@test.edu", name="Other Kid",
                 role="student", firebase_uid="uid-other", auth_status="active", is_active=True),
            User(id="u-warden", institution_id=INST_CENTRAL, email="warden@test.edu", name="Warden",
                 role="watchman", firebase_uid="uid-warden", auth_status="active", is_active=True),
        ])
        s.add_all([
            StudentProfile(id=1, institution_id=INST_PRIMARY, user_id="u-pri",
                           roll_number="P1", father_phone="9000000001"),
            StudentProfile(id=2, institution_id=INST_STATE, user_id="u-state",
                           roll_number="S1", father_phone="9000000002"),
            StudentProfile(id=3, institution_id=INST_IITJEE, user_id="u-iit",
                           roll_number="I1", father_phone="9000000003"),
            Admission(id="adm-state", institution_id=INST_STATE, application_no="A-S",
                      student_id="u-state", student_name="State Kid",
                      admission_no="ST-1", guardian_phone="9000000002", state="student", created_at=now),
            Admission(id="adm-iit", institution_id=INST_IITJEE, application_no="A-I",
                      student_id="u-iit", student_name="IIT Kid",
                      admission_no="II-1", guardian_phone="9000000003", state="student", created_at=now),
        ])
        s.add_all([
            OrgSharedService(id="oss-t1", organization_id=ORG_A, service_domain="transport",
                             provider_institution_id=INST_CENTRAL, consumer_institution_id=INST_PRIMARY,
                             status="active", billing_mode="wing_collected"),
            OrgSharedService(id="oss-t2", organization_id=ORG_A, service_domain="transport",
                             provider_institution_id=INST_CENTRAL, consumer_institution_id=INST_STATE,
                             status="active", billing_mode="wing_collected"),
            OrgSharedService(id="oss-t3", organization_id=ORG_A, service_domain="transport",
                             provider_institution_id=INST_CENTRAL, consumer_institution_id=INST_IITJEE,
                             status="active", billing_mode="wing_collected"),
            OrgSharedService(id="oss-h2", organization_id=ORG_A, service_domain="hostel",
                             provider_institution_id=INST_CENTRAL, consumer_institution_id=INST_STATE,
                             status="active", billing_mode="wing_collected"),
            OrgSharedService(id="oss-h3", organization_id=ORG_A, service_domain="hostel",
                             provider_institution_id=INST_CENTRAL, consumer_institution_id=INST_IITJEE,
                             status="active", billing_mode="wing_collected"),
            OrgSharedService(id="oss-k2", organization_id=ORG_A, service_domain="kitchen",
                             provider_institution_id=INST_CENTRAL, consumer_institution_id=INST_STATE,
                             status="active", billing_mode="wing_collected"),
        ])
        s.add_all([
            BusDevice(id=4, institution_id=INST_CENTRAL, device_uid="bus-04",
                      pairing_secret_hash="x", status="active"),
            BusTrip(id=1, institution_id=INST_CENTRAL, device_id=4, status="ACTIVE", started_at=now),
            Hostel(id="h-central", institution_id=INST_CENTRAL, name="Central Hostel", code="CH"),
            HostelBlock(id="hb-1", institution_id=INST_CENTRAL, hostel_id="h-central", name="A", code="A"),
            HostelFloor(id="hf-1", institution_id=INST_CENTRAL, hostel_id="h-central", block_id="hb-1", floor_number=1),
            RoomCategory(id="rc-1", institution_id=INST_CENTRAL, hostel_id="h-central", name="Double", code="DBL"),
            HostelRoom(id="hr-204", institution_id=INST_CENTRAL, hostel_id="h-central", block_id="hb-1",
                       floor_id="hf-1", category_id="rc-1", room_number="204", capacity=2),
            HostelSeat(id="hs-a", institution_id=INST_CENTRAL, hostel_id="h-central", room_id="hr-204",
                       seat_code="A", seat_number=1),
            HostelSeat(id="hs-b", institution_id=INST_CENTRAL, hostel_id="h-central", room_id="hr-204",
                       seat_code="B", seat_number=2),
            HostelSeat(id="hs-c", institution_id=INST_CENTRAL, hostel_id="h-central", room_id="hr-204",
                       seat_code="C", seat_number=3),
        ])
        s.add_all([
            AcademicTerm(id="term-state", institution_id=INST_STATE, code="2026-27", name="2026-27",
                         academic_year="2026-27", semester="1", starts_on=TODAY - timedelta(days=30),
                         ends_on=TODAY + timedelta(days=180)),
            FeeFirm(id="ff-state", institution_id=INST_STATE, name="State Fees", code="STATE"),
            FeeFirm(id="ff-central", institution_id=INST_CENTRAL, name="Central Fees", code="CENTRAL"),
            FeeHead(id="fh-tuition", institution_id=INST_STATE, firm_id="ff-state",
                    code="TUITION", name="Tuition", service_domain="tuition",
                    beneficiary_institution_id=INST_STATE),
            FeeHead(id="fh-hostel", institution_id=INST_STATE, firm_id="ff-state",
                    code="HOSTEL", name="Hostel", service_domain="hostel",
                    beneficiary_institution_id=INST_CENTRAL),
            FeeHead(id="fh-central-hostel", institution_id=INST_CENTRAL, firm_id="ff-central",
                    code="CHOSTEL", name="Central Hostel", service_domain="hostel",
                    beneficiary_institution_id=INST_CENTRAL),
            Course(code="CSE101", institution_id=INST_IITJEE, name="CSE101"),
            Section(id="sec-iit", institution_id=INST_IITJEE, name="IIT-A",
                    academic_year="2026-27", semester="1"),
        ])
        await s.commit()


def _org_client(factory, uid: str, email: str):
    import app.core.database as database
    import app.repositories.base_repository as base_repo
    from app.modules.me.router import router as me_router
    from app.modules.platform.router import router as platform_router

    org_router = importlib.import_module("app.modules.org.router")
    transport_api = importlib.import_module("app.api.v1.transport")
    app = FastAPI()
    app.include_router(org_router.router)
    app.include_router(me_router)
    app.include_router(platform_router)
    app.include_router(transport_api.admin_router)

    async def _verify(_token):
        return {"uid": uid, "email": email}

    patches = [
        patch("app.core.authorization._verify_firebase_token", _verify),
        patch.object(database, "get_session_factory", lambda: factory),
        patch.object(base_repo, "get_session_factory", lambda: factory),
    ]
    for p in patches:
        p.start()
    return TestClient(app), patches


def _h(host: str = "shantiniketan.intelliattend.app") -> dict[str, str]:
    return {"Authorization": "Bearer test", "Host": host}


# ── Task 0: P&L partial allocation & date bucketing ────────────────────


async def test_partial_allocation_pnl_reconciles_to_exact_paisa(db_factory):
    from app.models.accounts import Account, AccountHead, Voucher, VoucherLine
    from app.models.fee import FeeReceipt
    from app.models.org_cost_allocation import OrgCostAllocation

    await _seed(db_factory)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    async with db_factory() as s:
        s.add_all([
            FeeReceipt(id="r-state", institution_id=INST_STATE, student_id="u-state",
                       number="R-S", amount=Decimal("1500.00"), received_at=now),
            FeeReceipt(id="r-central", institution_id=INST_CENTRAL, student_id="u-state",
                       number="R-C", amount=Decimal("250.00"), received_at=now),
            AccountHead(id="ah-exp", institution_id=INST_CENTRAL, code="EXP", name="Exp",
                        category="EXPENSE", nature="DEBIT"),
            Account(id="ac-exp", institution_id=INST_CENTRAL, head_id="ah-exp", code="CASH", name="Cash"),
            Voucher(id="v-central", institution_id=INST_CENTRAL, voucher_no="V1",
                    voucher_date=TODAY, voucher_type="PAYMENT", status="POSTED",
                    total_debit=Decimal("1000.00"), total_credit=Decimal("1000.00")),
            VoucherLine(id="vl-central", institution_id=INST_CENTRAL, voucher_id="v-central",
                        account_id="ac-exp", head_id="ah-exp",
                        debit=Decimal("1000.00"), credit=Decimal("0")),
            OrgCostAllocation(id="rule-60", organization_id=ORG_A,
                              source_institution_id=INST_CENTRAL, target_institution_id=INST_STATE,
                              cost_category="all", allocation_method="fixed_percent",
                              weight_percent=Decimal("60.00"), effective_from=TODAY - timedelta(days=1)),
        ])
        await s.commit()

    client, patches = _org_client(db_factory, "uid-chair", "chair@shantiniketan.edu")
    try:
        r = client.get("/api/v1/org/overview/finance", headers=_h())
        assert r.status_code == 200, r.text
        d = r.json()
        units = {u["id"]: u for u in d["units"]}
        assert units[INST_STATE]["allocated_overhead_in"] == 600.0
        assert units[INST_CENTRAL]["allocated_overhead_out"] == 600.0
        assert d["org_totals"]["unallocated_central_expense"] == 400.0
        assert d["org_totals"]["net_surplus"] == 750.0  # 1750 - 1000
        assert sum(u["net_surplus"] for u in d["units"]) == pytest.approx(750.0)
        assert d["org_totals"]["net_surplus"] == pytest.approx(
            d["org_totals"]["direct_revenue"] - d["org_totals"]["direct_expense"]
        )
    finally:
        for p in reversed(patches):
            p.stop()


async def test_attendance_daily_trend_buckets_by_calendar_date(db_factory):
    from app.models.attendance_session import AttendanceRecord, AttendanceSession

    await _seed(db_factory)
    t1 = datetime.combine(TODAY, datetime.min.time()).replace(hour=9, tzinfo=None)
    t2 = datetime.combine(TODAY, datetime.min.time()).replace(hour=11, tzinfo=None)
    t3 = datetime.combine(TODAY - timedelta(days=1), datetime.min.time()).replace(hour=10, tzinfo=None)
    async with db_factory() as s:
        s.add_all([
            AttendanceSession(id="s1", institution_id=INST_STATE, course_code="CSE101",
                              section_id="sec-iit", faculty_id="u-warden", status="completed",
                              started_at=t1, created_at=t1),
            AttendanceSession(id="s2", institution_id=INST_STATE, course_code="CSE101",
                              section_id="sec-iit", faculty_id="u-warden", status="completed",
                              started_at=t2, created_at=t2),
            AttendanceSession(id="s3", institution_id=INST_STATE, course_code="CSE101",
                              section_id="sec-iit", faculty_id="u-warden", status="completed",
                              started_at=t3, created_at=t3),
            AttendanceRecord(id=1, institution_id=INST_STATE, session_id="s1",
                             student_id="u-state", status="present", scanned_at=t1),
            AttendanceRecord(id=2, institution_id=INST_STATE, session_id="s2",
                             student_id="u-state", status="absent", scanned_at=t2),
            AttendanceRecord(id=3, institution_id=INST_STATE, session_id="s3",
                             student_id="u-state", status="present", scanned_at=t3),
        ])
        await s.commit()
    client, patches = _org_client(db_factory, "uid-chair", "chair@shantiniketan.edu")
    try:
        r = client.get("/api/v1/org/overview/attendance",
                       params={"from_date": (TODAY - timedelta(days=2)).isoformat(),
                               "to_date": TODAY.isoformat()}, headers=_h())
        assert r.status_code == 200, r.text
        trend = r.json()["daily_trend"]
        assert len(trend) == 2
        assert all(len(b["date"]) == 10 for b in trend)
        by_date = {b["date"]: b for b in trend}
        assert by_date[TODAY.isoformat()]["records_total"] == 2
        assert by_date[TODAY.isoformat()]["records_present"] == 1
    finally:
        for p in reversed(patches):
            p.stop()


# ── Shared service authorization & read-only session ──────────────────


async def test_authorized_consumer_ids_and_shared_student_projection(db_factory):
    await _seed(db_factory)
    import app.core.database as database

    with patch.object(database, "get_session_factory", lambda: db_factory):
        assert await is_authorized_shared_consumer(INST_CENTRAL, INST_STATE, "transport") is True
        assert await is_authorized_shared_consumer(INST_CENTRAL, INST_PRIMARY, "transport") is True
        assert await is_authorized_shared_consumer(INST_CENTRAL, INST_OTHER, "transport") is False
        assert await is_authorized_shared_consumer(INST_CENTRAL, INST_PRIMARY, "hostel") is False

        student = await resolve_shared_student(INST_CENTRAL, "hostel", "u-state", INST_STATE)
        assert student["institution_id"] == INST_STATE
        assert student["parent_contact"] == "9000000002"
        assert student["admission_no"] == "S1"

        from fastapi import HTTPException

        with pytest.raises(HTTPException) as exc:
            await resolve_shared_student(INST_CENTRAL, "hostel", "u-other", INST_OTHER)
        assert exc.value.status_code == 403


# ── Shared Bus Tap ─────────────────────────────────────────────────────


async def test_shared_bus_tap_allows_authorized_wings_and_denies_foreign(db_factory):
    from fastapi import HTTPException

    from app.models.transport import BusDevice
    from app.schemas.transport_schema import TapRequest
    from app.services.transport_service import TransportService

    await _seed(db_factory)
    import app.core.database as database
    import app.repositories.base_repository as base_repo

    async with db_factory() as s:
        device = (await s.execute(select(BusDevice).where(BusDevice.id == 4))).scalar_one()

    identities = {
        "ABCD": {"institution_id": INST_PRIMARY, "active": True},
        "ABCE": {"institution_id": INST_STATE, "active": True},
        "ABCF": {"institution_id": INST_IITJEE, "active": True},
        "FF00": {"institution_id": INST_OTHER, "active": True},
    }

    async def _fake_lookup(_session, card_uid):
        return identities.get(card_uid)

    with patch.object(database, "get_session_factory", lambda: db_factory), \
         patch.object(base_repo, "get_session_factory", lambda: db_factory), \
         patch("app.services.transport_service.get_session_factory", lambda: db_factory), \
         patch("app.modules.rfid.registry.RfidRegistryService.lookup_any", _fake_lookup):
        for card in ("ABCD", "ABCE", "ABCF"):
            result = await TransportService.record_tap(device, TapRequest(card_uid=card, direction="IN"))
            assert result is not None
        with pytest.raises(HTTPException) as exc:
            await TransportService.record_tap(device, TapRequest(card_uid="FF00", direction="IN"))
        assert exc.value.status_code == 403
        assert exc.value.detail == "CARD_WRONG_TENANT"

        # Revoking a link denies that consumer's card.
        import app.core.tenancy.org_session as org_session

        async with db_factory() as s:
            from app.models.org_shared_service import OrgSharedService
            link = (await s.execute(select(OrgSharedService).where(OrgSharedService.id == "oss-t3"))).scalar_one()
            link.status = "revoked"
            await s.commit()
        with pytest.raises(HTTPException) as exc:
            await TransportService.record_tap(device, TapRequest(card_uid="ABCF", direction="IN"))
        assert exc.value.status_code == 403
        assert exc.value.detail == "CARD_WRONG_TENANT"


# ── Shared Hostel Allocation ──────────────────────────────────────────


async def test_shared_hostel_allocation_for_consumer_students(db_factory):
    import app.core.database as database
    from app.modules.hostel.service import HostelService

    await _seed(db_factory)
    with patch.object(database, "get_session_factory", lambda: db_factory), \
         patch("app.modules.hostel.service.get_session_factory", lambda: db_factory):
        a = await HostelService.allocate(
            INST_CENTRAL, None, "u-warden", "hs-a", "u-state",
            student_institution_id=INST_STATE,
        )
        b = await HostelService.allocate(
            INST_CENTRAL, None, "u-warden", "hs-b", "u-iit",
            student_institution_id=INST_IITJEE,
        )
        assert a["student_institution_id"] == INST_STATE
        assert b["student_institution_id"] == INST_IITJEE

        from fastapi import HTTPException

        with pytest.raises(HTTPException) as exc:
            await HostelService.allocate(
                INST_CENTRAL, None, "u-warden", "hs-c", "u-other",
                student_institution_id=INST_OTHER,
            )
        assert exc.value.status_code == 403


# ── Inter-Unit Fee Settlement ─────────────────────────────────────────


async def test_inter_unit_settlement_mode_a_mode_b_cancel_and_transfer(db_factory):
    from app.models.fee import FeeReceipt
    from app.models.fee_settlement import FeeReceiptAllocation
    from app.services.fee_service import FeeService

    await _seed(db_factory)
    import app.core.database as database
    import app.repositories.base_repository as base_repo

    client, patches = _org_client(db_factory, "uid-chair", "chair@shantiniketan.edu")
    try:
        h = _h()
        # PATCH existing hostel link to provider_direct billing (Central -> State)
        r = client.patch("/api/v1/org/shared-services/oss-h2", json={
            "billing_mode": "provider_direct",
        }, headers=h)
        assert r.status_code == 200, r.text

        # Mode A: State collects combined receipt with hostel head beneficiary=Central
        with patch.object(database, "get_session_factory", lambda: db_factory), \
             patch.object(base_repo, "get_session_factory", lambda: db_factory):
            async with db_factory() as session:
                from app.core.tenancy.context import TenantContext, set_tenant_context
                set_tenant_context(TenantContext(tenant_id=INST_STATE))
                try:
                    res = await FeeService.collect(
                        session=session, student_id="u-state", amount=1200.0,
                        mode="cash", head_id="fh-hostel",
                    )
                    await session.commit()
                finally:
                    from app.core.tenancy.context import clear_tenant_context
                    clear_tenant_context()
                receipt_id = res["id"]

            r = client.get("/api/v1/org/overview/settlements", headers=h)
            assert r.status_code == 200, r.text
            rows = r.json()["rows"]
            assert any(x["collecting_institution_id"] == INST_STATE
                       and x["beneficiary_institution_id"] == INST_CENTRAL
                       and x["collected_on_behalf"] == 1200.0 for x in rows), rows

            # Cancelling the receipt zeroes out the payable balance.
            async with db_factory() as session:
                receipt = await session.get(FeeReceipt, receipt_id)
                receipt.cancelled_at = datetime.now(timezone.utc).replace(tzinfo=None)
                await session.commit()
            r = client.get("/api/v1/org/overview/settlements", headers=h)
            assert r.json()["totals"]["net_payable_balance"] == 0.0

            # Mode B: Central direct hostel receipt for authorized State student.
            with patch("app.services.fee_service.get_session_factory", lambda: db_factory, create=True):
                async with db_factory() as session:
                    set_tenant_context(TenantContext(tenant_id=INST_CENTRAL))
                    try:
                        res_b = await FeeService.collect(
                            session=session, student_id="u-state", amount=700.0,
                            mode="cash", head_id="fh-central-hostel",
                            student_institution_id=INST_STATE,
                            beneficiary_institution_id=INST_CENTRAL,
                            service_domain="hostel",
                        )
                    finally:
                        clear_tenant_context()
                    assert res_b["id"]
                    await session.commit()
                    alloc = (await session.execute(select(FeeReceiptAllocation).where(
                        FeeReceiptAllocation.receipt_id == res_b["id"]
                    ))).scalar_one_or_none()
                    assert alloc is not None
                    assert alloc.student_institution_id == INST_STATE
                    assert alloc.collecting_institution_id == alloc.beneficiary_institution_id == INST_CENTRAL

                from fastapi import HTTPException
                with pytest.raises(HTTPException) as exc:
                    async with db_factory() as session:
                        set_tenant_context(TenantContext(tenant_id=INST_CENTRAL))
                        try:
                            await FeeService.collect(
                                session=session, student_id="u-other", amount=500.0,
                                mode="cash", head_id="fh-central-hostel",
                                student_institution_id=INST_OTHER,
                                beneficiary_institution_id=INST_CENTRAL,
                                service_domain="hostel",
                            )
                        finally:
                            clear_tenant_context()
                assert exc.value.status_code == 403

            # New Mode A receipt 1200, then record settlement transfer of 500.
            async with db_factory() as session:
                set_tenant_context(TenantContext(tenant_id=INST_STATE))
                try:
                    await FeeService.collect(session=session, student_id="u-state",
                                             amount=1200.0, mode="cash", head_id="fh-hostel")
                    await session.commit()
                finally:
                    clear_tenant_context()

        r = client.post("/api/v1/org/settlement-transfers", json={
            "from_institution_id": INST_STATE, "to_institution_id": INST_CENTRAL,
            "service_domain": "hostel", "amount": 500, "transfer_date": TODAY.isoformat(),
        }, headers=h)
        assert r.status_code == 201, r.text
        r = client.get("/api/v1/org/overview/settlements", headers=h)
        assert r.status_code == 200
        row = next(x for x in r.json()["rows"]
                   if x["collecting_institution_id"] == INST_STATE
                   and x["beneficiary_institution_id"] == INST_CENTRAL
                   and x["service_domain"] == "hostel")
        assert row["collected_on_behalf"] == 1200.0
        assert row["settled_amount"] == 500.0
        assert row["net_payable_balance"] == 700.0

        # org_finance_viewer can read settlements, cannot record transfers
        fin, fin_patches = _org_client(db_factory, "uid-fin", "cfo@shantiniketan.edu")
        try:
            assert fin.get("/api/v1/org/overview/settlements", headers=h).status_code == 200
            assert fin.post("/api/v1/org/settlement-transfers", json={
                "from_institution_id": INST_STATE, "to_institution_id": INST_CENTRAL,
                "service_domain": "hostel", "amount": 10, "transfer_date": TODAY.isoformat(),
            }, headers=h).status_code == 403
        finally:
            for p in reversed(fin_patches):
                p.stop()
    finally:
        for p in reversed(patches):
            p.stop()


def test_phase3_migration_head_no_existing_rls_policy_modified():
    from pathlib import Path

    from alembic.config import Config
    from alembic.script import ScriptDirectory

    backend = Path(__file__).resolve().parents[2]
    script = ScriptDirectory.from_config(Config(str(backend / "alembic.ini")))
    assert script.get_current_head() == "qa0130_plane_separation_no_platform_roles_in_tenant"
    src = (backend / "alembic" / "versions" / "qa0119_org_shared_services.py").read_text(encoding="utf-8")
    assert "DROP POLICY IF EXISTS tenant_isolation ON transport_passengers" in src
    assert "ALTER TABLE fee_receipts" not in src


async def test_refunded_receipt_clears_phantom_inter_unit_payable(db_factory):
    from decimal import Decimal as D

    from app.models.fee import FeeReceipt, FeeRefund
    from app.models.fee_settlement import FeeReceiptAllocation

    await _seed(db_factory)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    async with db_factory() as s:
        s.add_all([
            FeeReceipt(id="r-mix", institution_id=INST_STATE, student_id="u-state",
                       number="RMIX", amount=D("1200.00"), received_at=now),
            FeeReceiptAllocation(id="fra-mix", organization_id=ORG_A, receipt_id="r-mix",
                                 collecting_institution_id=INST_STATE,
                                 beneficiary_institution_id=INST_CENTRAL,
                                 student_id="u-state", student_institution_id=INST_STATE,
                                 service_domain="hostel", amount=D("1200.00")),
            FeeRefund(id="ref-mix", institution_id=INST_STATE, student_id="u-state",
                      receipt_id="r-mix", amount=D("400.00"), status="approved",
                      requested_at=now, updated_at=now, created_at=now),
            FeeRefund(id="ref-mix-pending", institution_id=INST_STATE, student_id="u-state",
                      receipt_id="r-mix", amount=D("500.00"), status="requested",
                      requested_at=now, updated_at=now, created_at=now),
        ])
        await s.commit()

    client, patches = _org_client(db_factory, "uid-chair", "chair@shantiniketan.edu")
    try:
        r = client.get("/api/v1/org/overview/settlements", headers=_h())
        assert r.status_code == 200, r.text
        row = next(x for x in r.json()["rows"]
                   if x["collecting_institution_id"] == INST_STATE
                   and x["beneficiary_institution_id"] == INST_CENTRAL)
        assert row["refunds_deducted"] == 400.0
        assert row["collected_on_behalf"] == 800.0
        assert row["net_payable_balance"] == 800.0
    finally:
        for p in reversed(patches):
            p.stop()
