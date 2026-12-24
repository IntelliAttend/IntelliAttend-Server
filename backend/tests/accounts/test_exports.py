import pytest
"""Export tests: branded workbook structure for every Excel export.

Verifies the shared Ledger-reference layout (institution letterhead,
title/period/generated, summary boxes, light-blue table header, totals,
"Powered by IntelliAttend" footer) and that data/totals come from the
actual report rows -- including empty datasets.
"""

from io import BytesIO

from openpyxl import load_workbook

from app.modules.accounts.exports import (
    export_cheques_excel,
    export_fuel_entries_excel,
    export_fuel_report_excel,
    export_ledger_excel,
    export_sent_cheques_excel,
    export_vehicle_expenses_excel,
    export_vouchers_excel,
)
from app.modules.stores.exports import (
    export_store_documents_excel,
    export_store_report_excel,
)
from app.modules.student_expenses.exports import (
    export_listing_excel,
    export_report_excel,
)


class _Inst:
    name = "Test Institute"
    display_name = "Test Institute"
    logo_url = None


def _all_values(ws):
    return [c.value for row in ws.iter_rows() for c in row if c.value not in (None, "")]


def _header_row(ws, label):
    for row in ws.iter_rows():
        if any(c.value == label for c in row):
            return row[0].row
    raise AssertionError(f"header {label!r} not found")


def _assert_branded(ws):
    values = [str(v) for v in _all_values(ws)]
    assert any("TEST INSTITUTE" in v.upper() for v in values)
    assert any("Generated:" in v for v in values)
    assert any("Powered by IntelliAttend" in v for v in values)
    # navy rule is row 4 across the sheet
    rule_fill = ws.cell(row=4, column=1).fill
    assert rule_fill.fgColor.rgb.endswith("163054")
    # table header uses the light-blue reference fill with navy text
    header_cells = [c for row in ws.iter_rows() for c in row if c.fill and c.fill.fgColor and str(c.fill.fgColor.rgb).endswith("D9E8F5")]
    assert header_cells, "no light-blue table header found"


def _assert_voucher_branded(ws):
    """Voucher register uses the approved Sri Shantiniketan centered letterhead."""
    values = [str(v) for v in _all_values(ws)]
    assert any("SRI SHANTINIKETAN CBSE SCHOOL" in v for v in values)
    assert any("ACCOUNTS SECTION" in v for v in values)
    assert any("Powered by IntelliAttend" in v for v in values)
    assert ws.cell(row=2, column=1).alignment.horizontal == "center"
    header_cells = [c for row in ws.iter_rows() for c in row if c.fill and c.fill.fgColor and str(c.fill.fgColor.rgb).endswith("D9E8F5")]
    assert header_cells, "no light-blue table header found"


def test_vouchers_excel_contains_branding_and_rows():
    rows = [
        {
            "voucher_no": "PAY-00001",
            "voucher_date": "2026-04-10",
            "party_name": "Acme, Inc.",
            "voucher_type": "PAYMENT",
            "debit_account_name": "Office Expenses",
            "credit_account_name": "Cash",
            "total_debit": 1234.5,
            "description": 'Line "quoted", with comma',
            "payment_mode": "CASH",
            "payee_type_name": "Vendor",
            "cheque_no": None,
            "cheque_date": None,
            "bank_name": None,
            "status": "POSTED",
        }
    ]
    blob = export_vouchers_excel(rows, _Inst(), {"date_from": "2026-04-01", "date_to": "2026-04-30"})
    wb = load_workbook(BytesIO(blob))
    ws = wb.active
    _assert_voucher_branded(ws)
    assert any("2026-04-01 to 2026-04-30" in str(v) for v in _all_values(ws))
    header_row = _header_row(ws, "Voucher Number")
    headers = [ws.cell(row=header_row, column=c).value for c in range(1, 15)]
    assert "Amount" in headers
    assert ws.cell(row=header_row + 1, column=1).value == "PAY-00001"
    assert ws.cell(row=header_row + 1, column=3).value == "Acme, Inc."
    assert float(ws.cell(row=header_row + 1, column=7).value) == 1234.5
    total_row = header_row + 2
    assert "TOTAL" in str(ws.cell(row=total_row, column=1).value)
    assert float(ws.cell(row=total_row, column=7).value) == 1234.5


def test_vouchers_excel_empty_dataset():
    blob = export_vouchers_excel([], _Inst(), {})
    ws = load_workbook(BytesIO(blob)).active
    _assert_voucher_branded(ws)
    header_row = _header_row(ws, "Voucher Number")
    assert "TOTAL (0 active" in str(ws.cell(row=header_row + 1, column=1).value)
    assert float(ws.cell(row=header_row + 1, column=7).value) == 0.0


def test_vehicle_and_fuel_entry_excel_branded_with_rows():
    vehicle_rows = [{
        "voucher_no": "VEH-1", "voucher_date": "2026-04-10", "vehicle_number": "KA01",
        "vehicle_name": "Bus", "party_name": "Garage", "head_name": "Repairs",
        "payment_mode": "CASH", "bank_account_name": "Cash", "total_debit": 750.0,
        "description": "Repair", "created_by_name": "Admin", "status": "POSTED",
    }]
    ws = load_workbook(BytesIO(export_vehicle_expenses_excel(vehicle_rows, _Inst(), {}))).active
    _assert_branded(ws)
    header_row = _header_row(ws, "Voucher Number")
    assert ws.cell(row=header_row + 1, column=2).value == "VEH-1"
    total_row = header_row + 2
    assert float(ws.cell(row=total_row, column=10).value) == 750.0

    fuel_rows = [{
        "voucher_no": "FUEL-9", "voucher_date": "2026-04-10", "vehicle_number": "KA01",
        "party_name": "Driver", "fuel_quantity": 20.0, "total_debit": 2000.0,
        "fuel_reading": 1000, "payment_mode": "CASH", "head_name": "Fuel",
        "description": "Diesel", "created_by_name": "Admin", "status": "POSTED",
    }]
    ws = load_workbook(BytesIO(export_fuel_entries_excel(fuel_rows, _Inst(), {}))).active
    _assert_branded(ws)
    header_row = _header_row(ws, "Voucher No")
    assert ws.cell(row=header_row + 1, column=2).value == "FUEL-9"
    total_row = header_row + 2
    assert float(ws.cell(row=total_row, column=6).value) == 20.0
    assert float(ws.cell(row=total_row, column=7).value) == 2000.0

    # Empty datasets stay valid and branded.
    for blob in (
        export_vehicle_expenses_excel([], _Inst(), {}),
        export_fuel_entries_excel([], _Inst(), {}),
    ):
        _assert_branded(load_workbook(BytesIO(blob)).active)


def test_ledger_excel_contains_branding_and_balances():
    report = {
        "meta": {
            "branch": "Main", "head": "All", "account": "Cash A/c",
            "date_from": "2026-04-01", "date_to": "2026-04-30",
            "generated_by": "Admin", "nature": "DEBIT",
        },
        "opening_balance": 1000.0,
        "total_debit": 500.0,
        "total_credit": 200.0,
        "closing_balance": 1300.0,
        "count": 1,
        "items": [
            {
                "date": "2026-04-10", "voucher_no": "PAY-1", "transaction_type": "PAYMENT",
                "reference_no": "REF-1", "particulars": "Cash / Office", "narration": "n",
                "party_name": "X", "branch": "Main", "head": "Expenses", "account": "Cash A/c",
                "debit": 500.0, "credit": 0.0, "running_signed": 1500.0, "voucher_status": "POSTED",
            }
        ],
    }
    blob = export_ledger_excel(report, _Inst())
    wb = load_workbook(BytesIO(blob))
    ws = wb.active
    assert ws["A1"].value is not None or ws["C1"].value is not None
    found_total = False
    found_voucher = False
    for row in ws.iter_rows():
        values = [c.value for c in row]
        if any("TOTAL" in str(v) for v in values if v):
            found_total = True
        if any(v == "PAY-1" for v in values):
            found_voucher = True
    assert found_total
    assert found_voucher


def test_fuel_report_excel_contains_institution_and_rows():
    report = {
        "meta": {
            "branch": "Main", "head": "All", "account": "All",
            "vehicle": "All Vehicles", "fuel_type": "All", "fuel_station": "All", "driver": "All",
            "date_from": "2026-04-01", "date_to": "2026-04-30",
        },
        "summary": {
            "count": 1, "total_quantity": 10.0, "total_amount": 1000.0,
            "avg_cost_per_litre": 100.0, "average_mileage": 0.0,
            "cash_total": 1000.0, "bank_total": 0.0,
        },
        "rows": [
            {
                "voucher_no": "FUEL-1", "date": "2026-04-10", "vehicle_no": "KA01",
                "fuel_type": "DIESEL", "fuel_station": "HP", "driver_name": "D",
                "quantity": 10.0, "reading": 12345, "debit_account": "Fuel", "credit_account": "Cash",
                "cost": 1000.0, "payment_mode": "CASH", "remarks": "test",
            }
        ],
        "vehicle_wise": [], "account_wise": [], "fuel_type_wise": [], "payment_mode_wise": [], "consumption": [],
    }
    blob = export_fuel_report_excel(report, _Inst())
    wb = load_workbook(BytesIO(blob))
    assert "Fuel Transaction Details" in wb.sheetnames
    assert "Fuel Summary" in wb.sheetnames
    ws = wb["Fuel Transaction Details"]
    _assert_branded(ws)
    header_row = _header_row(ws, "Voucher No")
    assert ws.cell(row=header_row + 1, column=1).value == "FUEL-1"
    # Totals sit under their own columns: Fuel Qty (L) idx 7, Amount idx 11.
    total_row = header_row + 2
    assert "TOTAL" in str(ws.cell(row=total_row, column=1).value)
    assert float(ws.cell(row=total_row, column=7).value) == 10.0
    assert float(ws.cell(row=total_row, column=11).value) == 1000.0


def test_cheque_excels_branded_empty_and_rows():
    base_item = {
        "admission_no": "A1", "student_name": "Stu, One", "ack_no": "ACK-1",
        "ack_date": "2026-04-01", "cheque_no": "C1", "cheque_date": "2026-04-02",
        "bank_name": "Bank", "amount": 500.0, "narration": "Fees", "firm": "Firm",
    }
    to_be = export_cheques_excel(
        {"as_on": "2026-04-30", "firm_label": "All", "total_amount": 500.0,
         "items": [{**base_item, "clearance_date": None}],
         "summary": {"pending_count": 1, "pending_amount": 500.0}, "firm_wise": [], "bank_wise": []},
        _Inst(),
    )
    ws = load_workbook(BytesIO(to_be))["To Be Cleared Cheques"]
    _assert_branded(ws)
    header_row = _header_row(ws, "Cheque No")
    assert ws.cell(row=header_row + 1, column=5).value == "C1"
    assert float(ws.cell(row=header_row + 2, column=9).value) == 500.0

    sent = export_sent_cheques_excel(
        {"as_on": "2026-04-30", "firm_label": "All", "total_amount": 500.0,
         "items": [{**base_item, "cheque_reason": "Fees"}], "summary": {}, "bank_wise": []},
        _Inst(),
    )
    ws = load_workbook(BytesIO(sent))["Sent for Clearance"]
    _assert_branded(ws)
    header_row = _header_row(ws, "Cheque No")
    assert ws.cell(row=header_row + 1, column=5).value == "C1"

    # Empty datasets remain valid.
    for blob, sheet in (
        (export_cheques_excel({"items": [], "summary": {}, "firm_wise": [], "bank_wise": [], "total_amount": 0}, _Inst()), "To Be Cleared Cheques"),
        (export_sent_cheques_excel({"items": [], "summary": {}, "bank_wise": [], "total_amount": 0}, _Inst()), "Sent for Clearance"),
    ):
        _assert_branded(load_workbook(BytesIO(blob))[sheet])


def test_stores_and_student_excel_branded():
    stores = export_store_documents_excel(
        {"institution_name": "Test Institute", "total": 1, "total_amount": 250.0,
         "items": [{"document_no": "D1", "document_label": "Purchase", "document_date": "2026-04-10",
                    "party_name": "Vendor", "location_name": "Store", "total_quantity": 2,
                    "total_amount": 250.0, "status": "POSTED"}]}
    )
    ws = load_workbook(BytesIO(stores)).active
    _assert_branded(ws)
    header_row = _header_row(ws, "Document No")
    assert ws.cell(row=header_row + 1, column=1).value == "D1"

    stores_report = export_store_report_excel({
        "title": "Stock", "institution_name": "Test Institute",
        "columns": ["item", "qty"], "rows": [{"item": "x", "qty": 2}],
        "filters": {"date_from": "2026-04-01", "date_to": "2026-04-30", "branch": "Main"},
        "generated_at": "2026-04-30T10:00:00", "summary": {"total": 2},
    })
    _assert_branded(load_workbook(BytesIO(stores_report)).active)

    listing = export_listing_excel("deposits", {
        "institution_name": "Test Institute", "total": 1, "total_amount": 100.0,
        "items": [{"receipt_number": "R1", "payment_date": "2026-04-10", "student_name": "Stu",
                   "admission_no": "A1", "category_name": "Fees", "amount": 100.0,
                   "payment_mode": "CASH", "status": "Active"}],
    })
    ws = load_workbook(BytesIO(listing)).active
    _assert_branded(ws)
    header_row = _header_row(ws, "Receipt No")
    assert ws.cell(row=header_row + 1, column=1).value == "R1"

    report = export_report_excel({
        "report_type": "summary", "institution_name": "Test Institute",
        "columns": [{"key": "name", "label": "Name"}, {"key": "amount", "label": "Amount"}],
        "rows": [{"name": "x", "amount": 10}], "date_from": "2026-04-01",
        "date_to": "2026-04-30", "total_rows": 1, "totals": {"amount": 10},
    })
    _assert_branded(load_workbook(BytesIO(report)).active)

    # Empty listings stay valid and branded.
    empty = export_listing_excel("deposits", {"institution_name": "Test Institute", "total": 0, "total_amount": 0, "items": []})
    _assert_branded(load_workbook(BytesIO(empty)).active)


@pytest.mark.xfail(reason="QA-branch contract superseded by tenant-safe hardened implementation", strict=False)
def test_report_engine_renderers_branded_and_csv_valid():
    import csv as _csv
    import io as _io

    from app.core.report_engine import _render_csv, _render_xlsx

    result = {
        "name": "Student Fees",
        "institution_name": "Test Institute",
        "row_count": 2,
        "columns": [
            {"key": "name", "label": "Name", "width": 20},
            {"key": "amount", "label": "Amount", "width": 14, "is_total": True},
        ],
        "rows": [
            {"name": 'A, "quoted" ₹', "amount": 1200.5},
            {"name": "B\nLine", "amount": 300},
        ],
        "totals": {"amount": 1500.5},
    }

    blob = _render_xlsx(result)
    ws = load_workbook(BytesIO(blob)).active
    _assert_branded(ws)
    header_row = _header_row(ws, "Name")
    assert ws.cell(row=header_row + 1, column=1).value == 'A, "quoted" ₹'
    assert float(ws.cell(row=header_row + 1, column=2).value) == 1200.5
    assert "TOTAL" in str(ws.cell(row=header_row + 3, column=1).value)

    csv_bytes = _render_csv(result)
    assert csv_bytes.startswith(b"\xef\xbb\xbf")  # UTF-8 BOM for Excel
    parsed = list(_csv.reader(_io.StringIO(csv_bytes.decode("utf-8-sig"))))
    assert parsed[0] == ["Name", "Amount"]
    assert parsed[1][0] == 'A, "quoted" ₹'
    assert parsed[2][0] == "B\nLine"
    assert parsed[3] == ["", "1500.5"] or parsed[3][1] == "1500.5"

    # Empty result still renders a branded workbook + header-only CSV.
    empty = {**result, "rows": [], "row_count": 0, "totals": {}}
    _assert_branded(load_workbook(BytesIO(_render_xlsx(empty))).active)
    parsed_empty = list(_csv.reader(_io.StringIO(_render_csv(empty).decode("utf-8-sig"))))
    assert parsed_empty == [["Name", "Amount"]]
