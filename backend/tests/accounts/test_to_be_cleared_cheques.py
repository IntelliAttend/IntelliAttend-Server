"""To Be Cleared Cheques: intake, filters, bulk clearance submission, history.

These tests prove the module is database-backed: a cheque received from a
student is linked to the real student/admission/firm rows, the as-on and firm
filters read the same stored data, and a bulk submission moves every selected
cheque (and nothing else) with its append-only history and audit trail.
"""

from datetime import UTC, date, datetime, timedelta
from io import BytesIO

import pytest
from openpyxl import load_workbook
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.core.tenancy.context import tenant_scope
from app.models import (
    AcademicTerm,
    AccountsSettings,
    Admission,
    Cheque,
    ChequeEvent,
    FeeFirm,
    FeeReceipt,
    Institution,
    LedgerEntry,
    User,
    Voucher,
)
from app.models.base import Base
from app.modules.accounts.service import AccountsError, AccountsService

TENANT = "inst-cheques"
OTHER_TENANT = "inst-cheques-other"
from app.core.time import tenant_today

TODAY = tenant_today()


async def _setup(monkeypatch):
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        session.add(Institution(id=TENANT, name="Cheque Test School", slug="cheque-test"))
        session.add(AcademicTerm(id="qa-term-TENANT", institution_id=TENANT, code="2026-27-1", name="QA Term", academic_year="2026-27", semester="1", status="active"))
        session.add(Institution(id=OTHER_TENANT, name="Other School", slug="other-school"))
        session.add(AcademicTerm(id="qa-term-OTHER_TENANT", institution_id=OTHER_TENANT, code="2026-27-1", name="QA Term", academic_year="2026-27", semester="1", status="active"))
        session.add(AccountsSettings(institution_id=TENANT))
        session.add(AccountsSettings(institution_id=OTHER_TENANT))
        session.add(
            User(
                id="stu-1", institution_id=TENANT, email="asha@example.com",
                role="student", name="Asha Rao",
            )
        )
        session.add(
            User(
                id="stu-2", institution_id=TENANT, email="vikram@example.com",
                role="student", name="Vikram Sharma",
            )
        )
        session.add(
            Admission(
                id="adm-1", institution_id=TENANT, application_no="APP-1",
                admission_no="ADM-2026-001", student_name="Asha Rao", student_id="stu-1",
            )
        )
        session.add(
            Admission(
                id="adm-2", institution_id=TENANT, application_no="APP-2",
                admission_no="ADM-2026-002", student_name="Vikram Sharma", student_id="stu-2",
            )
        )
        session.add(FeeFirm(id="firm-1", institution_id=TENANT, code="TUITION", name="Tuition Firm"))
        session.add(FeeFirm(id="firm-2", institution_id=TENANT, code="TRANSPORT", name="Transport Firm"))
        session.add(
            FeeReceipt(
                id="rcpt-1", institution_id=TENANT, student_id="stu-1",
                number="RCPT-1", amount=1500, mode="cheque",
            )
        )
        await session.commit()
    monkeypatch.setattr("app.modules.accounts.service.get_session_factory", lambda: factory)
    return factory


async def _receive(index: int = 1, **overrides):
    payload = {
        "cheque_no": f"CHQ-{index:04d}",
        "bank_name": "State Bank",
        "cheque_date": TODAY.isoformat(),
        "amount": 1500,
        "student_id": "stu-1",
        "firm_id": "firm-1",
        "narration": "Term fee cheque",
        **overrides,
    }
    return await AccountsService.receive_cheque(TENANT, "actor-1", payload)


@pytest.mark.asyncio
async def test_receive_cheque_validates_and_links_real_records(monkeypatch):
    await _setup(monkeypatch)
    with tenant_scope(TENANT, role="admin"):
        created = await _receive(1, fee_receipt_id="rcpt-1")
        assert created["status"] == "RECEIVED"
        assert created["ack_no"].startswith("ACK")

        listing = await AccountsService.to_be_cleared_cheques(TENANT, {})
        assert listing["total"] == 1
        row = listing["items"][0]
        assert row["admission_no"] == "ADM-2026-001"
        assert row["student_name"] == "Asha Rao"
        assert row["firm"] == "Tuition Firm"
        assert row["amount"] == 1500.0
        assert row["cheque_no"] == "CHQ-0001"
        assert row["fee_receipt_id"] == "rcpt-1"
        assert listing["summary"]["pending_count"] == 1
        assert listing["summary"]["pending_amount"] == 1500.0
        assert listing["firm_wise"][0]["firm"] == "Tuition Firm"
        assert listing["bank_wise"][0]["bank"] == "State Bank"

        for overrides, error in (
            ({"cheque_no": "CHQ-0001"}, "DUPLICATE_CHEQUE"),
            ({"cheque_no": ""}, "CHEQUE_NUMBER_REQUIRED"),
            ({"amount": 0}, "CHEQUE_AMOUNT_MUST_BE_POSITIVE"),
            ({"student_id": "missing"}, "STUDENT_NOT_FOUND"),
            ({"firm_id": "missing"}, "FIRM_NOT_FOUND"),
            ({"fee_receipt_id": "missing"}, "FEE_RECEIPT_NOT_FOUND"),
            ({"bank_name": ""}, "BANK_NAME_REQUIRED"),
            ({"expected_clearance_date": (TODAY - timedelta(days=3)).isoformat()}, "INVALID_CLEARANCE_DATE"),
        ):
            with pytest.raises(AccountsError) as exc:
                await _receive(9, **overrides)
            assert str(exc.value) == error, overrides


@pytest.mark.asyncio
async def test_as_on_firm_search_sort_and_pagination(monkeypatch):
    await _setup(monkeypatch)
    with tenant_scope(TENANT, role="admin"):
        await _receive(1, cheque_date=(TODAY - timedelta(days=20)).isoformat())
        await _receive(2, amount=2500, firm_id="firm-2", student_id="stu-2")
        await _receive(3, amount=500)

        all_rows = await AccountsService.to_be_cleared_cheques(TENANT, {})
        assert all_rows["total"] == 3
        assert all_rows["total_amount"] == 4500.0

        historical = await AccountsService.to_be_cleared_cheques(
            TENANT, {"as_on": (TODAY - timedelta(days=10)).isoformat()}
        )
        assert historical["total"] == 1
        assert historical["items"][0]["cheque_no"] == "CHQ-0001"

        firm = await AccountsService.to_be_cleared_cheques(TENANT, {"firm_id": "firm-2"})
        assert firm["total"] == 1
        assert firm["items"][0]["cheque_no"] == "CHQ-0002"

        by_admission = await AccountsService.to_be_cleared_cheques(
            TENANT, {"search": "ADM-2026-002"}
        )
        assert by_admission["total"] == 1
        assert by_admission["items"][0]["student_name"] == "Vikram Sharma"

        by_student = await AccountsService.to_be_cleared_cheques(
            TENANT, {"search": "asha"}
        )
        assert by_student["total"] == 2

        sorted_rows = await AccountsService.to_be_cleared_cheques(
            TENANT, {"sort_by": "amount", "sort_dir": "asc"}
        )
        assert [row["amount"] for row in sorted_rows["items"]] == [500.0, 1500.0, 2500.0]

        page_two = await AccountsService.to_be_cleared_cheques(
            TENANT, {"page": 2, "page_size": 2}
        )
        assert page_two["total"] == 3
        assert len(page_two["items"]) == 1

        firms = await AccountsService.cheque_firms(TENANT)
        assert {firm["name"] for firm in firms} == {"Tuition Firm", "Transport Firm"}


@pytest.mark.asyncio
async def test_send_for_clearance_is_bulk_and_append_only(monkeypatch):
    await _setup(monkeypatch)
    with tenant_scope(TENANT, role="admin"):
        first = await _receive(1)
        second = await _receive(2, amount=700)

        with pytest.raises(AccountsError) as exc:
            await AccountsService.send_cheques_for_clearance(TENANT, "actor", [])
        assert str(exc.value) == "NO_CHEQUES_SELECTED"

        with pytest.raises(AccountsError) as exc:
            await AccountsService.send_cheques_for_clearance(
                TENANT, "actor", [first["id"], "missing"]
            )
        assert str(exc.value) == "CHEQUE_NOT_FOUND"

        sent = await AccountsService.send_cheques_for_clearance(
            TENANT, "actor", [first["id"], second["id"]], TODAY.isoformat(), "Deposited at bank"
        )
        assert sent["updated"] == 2
        assert sent["total_amount"] == 2200.0
        assert sent["sent_on"] == TODAY.isoformat()

        # Submitted cheques leave the pending list but stay in the register.
        pending = await AccountsService.to_be_cleared_cheques(TENANT, {})
        assert pending["total"] == 0
        register = await AccountsService.list_cheques(TENANT)
        assert {row["status"] for row in register} == {"SENT_FOR_CLEARANCE"}
        assert all(row["deposit_date"] == TODAY.isoformat() for row in register)

        with pytest.raises(AccountsError) as exc:
            await AccountsService.send_cheques_for_clearance(TENANT, "actor", [first["id"]])
        assert str(exc.value) == "CHEQUE_NOT_PENDING"

        history = await AccountsService.clearance_history(TENANT, {})
        submitted = [item for item in history["items"] if item["to_status"] == "SENT_FOR_CLEARANCE"]
        assert len(submitted) == 2
        assert all(item["submission_date"] == TODAY.isoformat() for item in submitted)

        detail = await AccountsService.cheque_detail(TENANT, first["id"])
        assert [event["to_status"] for event in detail["history"]] == [
            "RECEIVED",
            "SENT_FOR_CLEARANCE",
        ]
        assert detail["history"][-1]["submission_date"] == TODAY.isoformat()


@pytest.mark.asyncio
async def test_status_lifecycle_transitions_are_validated(monkeypatch):
    await _setup(monkeypatch)
    with tenant_scope(TENANT, role="admin"):
        cheque = await _receive(1)

        with pytest.raises(AccountsError) as exc:
            await AccountsService.transition_cheque(TENANT, "actor", cheque["id"], "NOT_A_STATE")
        assert str(exc.value) == "INVALID_CHEQUE_STATE"

        with pytest.raises(AccountsError) as exc:
            await AccountsService.transition_cheque(TENANT, "actor", cheque["id"], "CLEARED")
        assert str(exc.value) == "INVALID_CHEQUE_TRANSITION"

        await AccountsService.transition_cheque(TENANT, "actor", cheque["id"], "ON_HOLD", {"reason": "Bank holiday"})
        await AccountsService.transition_cheque(TENANT, "actor", cheque["id"], "SENT_FOR_CLEARANCE")
        cleared = await AccountsService.transition_cheque(
            TENANT, "actor", cheque["id"], "CLEARED",
            {"clearance_date": TODAY.isoformat(), "transaction_reference": "UTR-1"},
        )
        assert cleared["status"] == "CLEARED"

        with pytest.raises(AccountsError) as exc:
            await AccountsService.transition_cheque(TENANT, "actor", cheque["id"], "BOUNCED")
        assert str(exc.value) == "INVALID_CHEQUE_TRANSITION"

        with pytest.raises(AccountsError) as exc:
            await AccountsService.transition_cheque(TENANT, "actor", cheque["id"], "CLEARED")
        assert str(exc.value) == "CHEQUE_STATE_UNCHANGED"

        detail = await AccountsService.cheque_detail(TENANT, cheque["id"])
        assert [event["to_status"] for event in detail["history"]] == [
            "RECEIVED", "ON_HOLD", "SENT_FOR_CLEARANCE", "CLEARED",
        ]


@pytest.mark.asyncio
async def test_tenant_isolation_and_exports(monkeypatch):
    factory = await _setup(monkeypatch)
    with tenant_scope(TENANT, role="admin"):
        await _receive(1)
        await _receive(2, amount=800)

        other = await AccountsService.to_be_cleared_cheques(OTHER_TENANT, {})
        assert other["total"] == 0
        with pytest.raises(AccountsError) as exc:
            await AccountsService.cheque_detail(OTHER_TENANT, (await AccountsService.to_be_cleared_cheques(TENANT, {}))["items"][0]["id"])
        assert str(exc.value) == "CHEQUE_NOT_FOUND"

        excel = await AccountsService.export_cheques(TENANT, {}, "excel")
        workbook = load_workbook(BytesIO(excel))
        assert workbook.sheetnames == ["To Be Cleared Cheques", "Cheque Summary"]
        sheet = workbook["To Be Cleared Cheques"]
        # Branded layout: letterhead + summary boxes push the table header down.
        header_row = next(r[0].row for r in sheet.iter_rows() if any(c.value == "Admission No" for c in r))
        assert sheet.cell(row=header_row, column=1).value == "Admission No"
        assert sheet.cell(row=header_row + 1, column=1).value == "ADM-2026-001"
        total_row = next(r[0].row for r in sheet.iter_rows() if any("TOTAL (2 cheques)" in str(c.value) for c in r if c.value))
        assert sheet.cell(row=total_row, column=9).value == 2300

        pdf = await AccountsService.export_cheques(TENANT, {}, "pdf")
        assert pdf[:4] == b"%PDF"

    async with factory() as session:
        rows = (await session.execute(select(Cheque))).scalars().all()
        assert len(rows) == 2
        events = (await session.execute(select(ChequeEvent))).scalars().all()
        assert len(events) == 2


# ── Sent for Clearance ──────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_sent_list_appears_after_submission_and_supports_filters(monkeypatch):
    await _setup(monkeypatch)
    with tenant_scope(TENANT, role="admin"):
        first = await _receive(1, bank_name="State Bank")
        await _receive(2, amount=2500, firm_id="firm-2", student_id="stu-2", bank_name="HDFC Bank")
        await _receive(3, amount=500, cheque_date=(TODAY - timedelta(days=15)).isoformat())

        empty = await AccountsService.sent_for_clearance_cheques(TENANT, {})
        assert empty["total"] == 0

        await AccountsService.send_cheques_for_clearance(
            TENANT, "actor", [first["id"]], TODAY.isoformat()
        )
        sent = await AccountsService.sent_for_clearance_cheques(TENANT, {})
        assert sent["total"] == 1
        row = sent["items"][0]
        assert row["cheque_no"] == "CHQ-0001"
        assert row["admission_no"] == "ADM-2026-001"
        assert row["student_name"] == "Asha Rao"
        assert row["cheque_reason"] == "Awaiting bank clearance"
        assert row["sent_for_clearance_date"] == TODAY.isoformat()
        assert sent["summary"]["awaiting_count"] == 1
        assert sent["summary"]["awaiting_amount"] == 1500.0

        before_sent = await AccountsService.sent_for_clearance_cheques(
            TENANT, {"as_on": (TODAY - timedelta(days=1)).isoformat()}
        )
        assert before_sent["total"] == 0

        by_firm = await AccountsService.sent_for_clearance_cheques(TENANT, {"firm_id": "firm-2"})
        assert by_firm["total"] == 0
        by_bank = await AccountsService.sent_for_clearance_cheques(TENANT, {"bank_name": "State Bank"})
        assert by_bank["total"] == 1
        by_search = await AccountsService.sent_for_clearance_cheques(TENANT, {"search": "asha"})
        assert by_search["total"] == 1
        no_search = await AccountsService.sent_for_clearance_cheques(TENANT, {"search": "vikram"})
        assert no_search["total"] == 0


@pytest.mark.asyncio
async def test_generate_receipt_creates_one_receipt_and_posts_ledger(monkeypatch):
    factory = await _setup(monkeypatch)
    with tenant_scope(TENANT, role="admin"):
        cheque = await _receive(1)
        await AccountsService.send_cheques_for_clearance(
            TENANT, "actor", [cheque["id"]], TODAY.isoformat()
        )
        result = await AccountsService.generate_cheque_receipts(
            TENANT, "actor", [cheque["id"]], TODAY.isoformat(), "Bank confirmed"
        )
        assert result["updated"] == 1
        assert result["total_amount"] == 1500.0
        assert len(result["receipts"]) == 1
        receipt_id = result["receipts"][0]["id"]
        assert result["receipts"][0]["number"].startswith("RCPT")

        pending = await AccountsService.to_be_cleared_cheques(TENANT, {})
        sent = await AccountsService.sent_for_clearance_cheques(TENANT, {})
        assert pending["total"] == 0
        assert sent["total"] == 0

        detail = await AccountsService.cheque_detail(TENANT, cheque["id"])
        assert detail["status"] == "CLEARED"
        assert detail["fee_receipt_id"] == receipt_id
        assert detail["clearance_date"] == TODAY.isoformat()

        receipt = await AccountsService.cheque_receipt(TENANT, receipt_id)
        assert receipt["number"] == result["receipts"][0]["number"]
        assert receipt["student_name"] == "Asha Rao"
        assert receipt["admission_no"] == "ADM-2026-001"
        assert receipt["cheque_no"] == "CHQ-0001"
        assert receipt["mode"] == "CHEQUE"
        assert receipt["status"] == "CLEARED"

        with pytest.raises(AccountsError) as exc:
            await AccountsService.generate_cheque_receipts(TENANT, "actor", [cheque["id"]])
        assert str(exc.value) == "CHEQUE_NOT_SENT_FOR_CLEARANCE"

        pdf = await AccountsService.cheque_receipt_pdf(TENANT, receipt_id)
        assert pdf[:4] == b"%PDF"

    async with factory() as session:
        receipts = (await session.execute(select(FeeReceipt))).scalars().all()
        # The setup's provisional rcpt-1 plus exactly one generated receipt.
        assert len(receipts) == 2
        vouchers = (await session.execute(select(Voucher))).scalars().all()
        assert len(vouchers) == 1
        assert vouchers[0].source_domain == "FEES"
        assert vouchers[0].reference_no == receipt_id
        entries = (await session.execute(select(LedgerEntry))).scalars().all()
        assert len(entries) == 2
        assert sum(entry.debit for entry in entries) == sum(entry.credit for entry in entries)


@pytest.mark.asyncio
async def test_generate_receipt_reuses_provisional_receipt(monkeypatch):
    factory = await _setup(monkeypatch)
    with tenant_scope(TENANT, role="admin"):
        cheque = await _receive(1, fee_receipt_id="rcpt-1")
        await AccountsService.send_cheques_for_clearance(TENANT, "actor", [cheque["id"]])
        result = await AccountsService.generate_cheque_receipts(TENANT, "actor", [cheque["id"]])
        assert [item["id"] for item in result["receipts"]] == ["rcpt-1"]

    async with factory() as session:
        receipts = (await session.execute(select(FeeReceipt))).scalars().all()
        assert len(receipts) == 1


@pytest.mark.asyncio
async def test_return_cheque_cancels_receipt_and_reverses_ledger(monkeypatch):
    factory = await _setup(monkeypatch)
    with tenant_scope(TENANT, role="admin"):
        cheque = await _receive(1, fee_receipt_id="rcpt-1")
        await AccountsService.send_cheques_for_clearance(TENANT, "actor", [cheque["id"]])

    async with factory() as session:
        posted = await AccountsService.post_fee_receipt(
            session, TENANT, "actor", {"receipt_id": "rcpt-1", "amount": 1500, "mode": "CHEQUE"}
        )
        assert posted and posted["status"] == "POSTED"
        await session.commit()

    with tenant_scope(TENANT, role="admin"):
        for bad, expected in (
            ({}, "RETURN_REASON_REQUIRED"),
            ({"return_reason": "Made Up"}, "INVALID_RETURN_REASON"),
            ({"return_reason": "Other"}, "RETURN_REMARKS_REQUIRED"),
        ):
            with pytest.raises(AccountsError) as exc:
                await AccountsService.return_cheques(TENANT, "actor", [cheque["id"]], TODAY.isoformat(), **bad)
            assert str(exc.value) == expected

        result = await AccountsService.return_cheques(
            TENANT, "actor", [cheque["id"]], TODAY.isoformat(),
            "Insufficient Funds", "Bank memo 12",
        )
        assert result["updated"] == 1
        assert result["return_reason"] == "Insufficient Funds"

        sent = await AccountsService.sent_for_clearance_cheques(TENANT, {})
        assert sent["total"] == 0
        detail = await AccountsService.cheque_detail(TENANT, cheque["id"])
        assert detail["status"] == "BOUNCED"
        assert detail["returned_date"] == TODAY.isoformat()
        assert detail["return_reason"] == "Insufficient Funds"
        assert detail["return_remarks"] == "Bank memo 12"
        assert [event["to_status"] for event in detail["history"]] == [
            "RECEIVED", "SENT_FOR_CLEARANCE", "BOUNCED",
        ]
        assert detail["history"][-1]["return_reason"] == "Insufficient Funds"

        with pytest.raises(AccountsError) as exc:
            await AccountsService.return_cheques(TENANT, "actor", [cheque["id"]], TODAY.isoformat(), "Other", "again")
        assert str(exc.value) == "CHEQUE_NOT_SENT_FOR_CLEARANCE"

    async with factory() as session:
        receipt = (await session.execute(select(FeeReceipt))).scalar_one()
        assert receipt.cancelled_at is not None
        voucher = (await session.execute(select(Voucher))).scalar_one()
        assert voucher.status == "CANCELLED"
        entries = (await session.execute(select(LedgerEntry))).scalars().all()
        # 2 posted entries + 2 reversing entries; the cheque row is preserved.
        assert len(entries) == 4
        cheques = (await session.execute(select(Cheque))).scalars().all()
        assert len(cheques) == 1

    # The student's due is restored: the cancelled receipt no longer counts as paid.
    from app.services.fee_service import FeeService

    async with factory() as session:
        with tenant_scope(TENANT, role="admin"):
            ledger = await FeeService.ledger(session, "stu-1")
    assert ledger["totals"]["paid"] == 0


@pytest.mark.asyncio
async def test_return_reasons_are_database_backed(monkeypatch):
    factory = await _setup(monkeypatch)
    with tenant_scope(TENANT, role="admin"):
        reasons = await AccountsService.cheque_return_reasons(TENANT)
        assert "Insufficient Funds" in reasons["reasons"]
        assert "Other" in reasons["reasons"]

    async with factory() as session:
        settings = (
            await session.execute(
                select(AccountsSettings).where(AccountsSettings.institution_id == TENANT)
            )
        ).scalar_one()
        settings.cheque_return_reasons = ["Custom Reason"]
        await session.commit()

    with tenant_scope(TENANT, role="admin"):
        reasons = await AccountsService.cheque_return_reasons(TENANT)
        assert reasons["reasons"] == ["Custom Reason"]
        cheque = await _receive(1)
        await AccountsService.send_cheques_for_clearance(TENANT, "actor", [cheque["id"]])
        with pytest.raises(AccountsError) as exc:
            await AccountsService.return_cheques(TENANT, "actor", [cheque["id"]], return_reason="Other", remarks="x")
        assert str(exc.value) == "INVALID_RETURN_REASON"
        returned = await AccountsService.return_cheques(
            TENANT, "actor", [cheque["id"]], return_reason="Custom Reason"
        )
        assert returned["return_reason"] == "Custom Reason"


@pytest.mark.asyncio
async def test_sent_exports_and_tenant_isolation(monkeypatch):
    await _setup(monkeypatch)
    with tenant_scope(TENANT, role="admin"):
        cheque = await _receive(1)
        await AccountsService.send_cheques_for_clearance(TENANT, "actor", [cheque["id"]])

        other = await AccountsService.sent_for_clearance_cheques(OTHER_TENANT, {})
        assert other["total"] == 0
        with pytest.raises(AccountsError) as exc:
            await AccountsService.generate_cheque_receipts(OTHER_TENANT, "actor", [cheque["id"]])
        assert str(exc.value) == "CHEQUE_NOT_FOUND"

        excel = await AccountsService.export_cheques(TENANT, {}, "excel", "sent")
        workbook = load_workbook(BytesIO(excel))
        assert workbook.sheetnames == ["Sent for Clearance", "Clearance Summary"]
        sheet = workbook["Sent for Clearance"]
        header_row = next(r[0].row for r in sheet.iter_rows() if any(c.value == "Admission No" for c in r))
        assert sheet.cell(row=header_row, column=11).value == "Cheque Reason"
        assert sheet.cell(row=header_row + 1, column=1).value == "ADM-2026-001"
        pdf = await AccountsService.export_cheques(TENANT, {}, "pdf", "sent")
        assert pdf[:4] == b"%PDF"


@pytest.mark.asyncio
async def test_generate_receipt_rolls_back_on_failure(monkeypatch):
    factory = await _setup(monkeypatch)
    with tenant_scope(TENANT, role="admin"):
        first = await _receive(1)
        second = await _receive(2)
        await AccountsService.send_cheques_for_clearance(TENANT, "actor", [first["id"], second["id"]])

    async with factory() as session:
        receipt = (await session.execute(select(FeeReceipt).where(FeeReceipt.id == "rcpt-1"))).scalar_one()
        receipt.cancelled_at = datetime.now(UTC)
        cheque_row = (await session.execute(select(Cheque).where(Cheque.id == second["id"]))).scalar_one()
        cheque_row.fee_receipt_id = "rcpt-1"
        await session.commit()

    with tenant_scope(TENANT, role="admin"):
        with pytest.raises(AccountsError) as exc:
            await AccountsService.generate_cheque_receipts(TENANT, "actor", [first["id"], second["id"]])
        assert str(exc.value) == "RECEIPT_CANCELLED"
        detail = await AccountsService.cheque_detail(TENANT, first["id"])
        assert detail["status"] == "SENT_FOR_CLEARANCE"
        assert detail["fee_receipt_id"] is None

    async with factory() as session:
        receipts = (await session.execute(select(FeeReceipt))).scalars().all()
        assert len(receipts) == 1
