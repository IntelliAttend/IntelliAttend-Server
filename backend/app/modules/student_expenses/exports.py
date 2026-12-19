"""Student Expenses exports: receipts, registers and reports to Excel / PDF."""

from __future__ import annotations

import io
from datetime import date, datetime
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from app.core.time import now as tenant_now
from app.modules.accounts.exports import (
    BLUE,
    BORDER,
    NAVY,
    WHITE,
    _excel_footer,
    _excel_page_setup,
    _excel_total_row,
    _header,
    _money,
    _pdf_text,
    _PdfBuilder,
    _powered_by_footer,
    style_branded_sheet_from_meta,
)

LISTING_COLUMNS: dict[str, tuple[tuple[str, str, int], ...]] = {
    "deposits": (
        ("receipt_number", "Receipt No", 16), ("payment_date", "Date", 12),
        ("student_name", "Student", 22), ("admission_no", "Admission No", 14),
        ("category_name", "Category", 18), ("amount", "Amount", 14),
        ("payment_mode", "Mode", 12), ("status", "Status", 12),
    ),
    "transactions": (
        ("transaction_no", "Transaction No", 18), ("txn_date", "Date", 12),
        ("student_name", "Student", 22), ("admission_no", "Admission No", 14),
        ("transaction_type", "Type", 13), ("amount", "Amount", 14),
        ("payment_mode", "Mode", 12), ("payment_status", "Payment", 12), ("status", "Status", 12),
    ),
    "paybacks": (
        ("refund_no", "Refund No", 16), ("refund_date", "Date", 12),
        ("student_name", "Student", 22), ("admission_no", "Admission No", 14),
        ("refund_category", "Category", 18), ("amount", "Amount", 14),
        ("approval_status", "Approval", 12), ("refund_status", "Status", 12),
    ),
}
LISTING_LABELS = {"deposits": "DEPOSIT REGISTER", "transactions": "EXPENSE REGISTER", "paybacks": "PAYBACK REGISTER"}


def _style_sheet(sheet: Any, title: str, meta: list[str], columns: list[str], widths: list[int]) -> int:
    """Shared branded layout (Ledger reference) — see accounts.exports."""
    return style_branded_sheet_from_meta(sheet, title, meta, columns, widths)


def _write_rows(sheet: Any, rows: list[dict], columns: list[str], start_row: int) -> int:
    row_index = start_row
    for row in rows:
        row_index += 1
        for column_index, key in enumerate(columns, start=1):
            value = row.get(key)
            if key in {"payment_date", "txn_date", "refund_date", "date", "document_date"} and value:
                try:
                    value = date.fromisoformat(str(value)[:10])
                except ValueError:
                    pass
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                value = float(value)
            cell = sheet.cell(row=row_index, column=column_index, value=value)
            cell.font = Font(size=9)
            cell.alignment = Alignment(
                vertical="center",
                horizontal="right" if isinstance(value, float) else "left",
                wrap_text=isinstance(value, str) and len(value) > 30,
            )
            if key in {"payment_date", "txn_date", "refund_date", "date"}:
                cell.number_format = "dd-mm-yyyy"
            if isinstance(value, float):
                cell.number_format = "#,##0.00"
    return row_index


def export_listing_excel(kind: str, listing: dict[str, Any]) -> bytes:
    label = LISTING_LABELS.get(kind, "REGISTER")
    spec = LISTING_COLUMNS.get(kind, LISTING_COLUMNS["transactions"])
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = label.title()
    columns = [key for key, _, _ in spec]
    widths = [width for _, _, width in spec]
    header_row = _style_sheet(
        sheet, f"{listing.get('institution_name') or 'IntelliAttend'} — {label.title()}",
        [f"Filtered records: {listing.get('total')}", f"Filtered amount: {_money(listing.get('total_amount'))}",
         f"Generated: {tenant_now().strftime('%d-%m-%Y %H:%M')}"],
        [label_ for _, label_, _ in spec], widths,
    )
    last = _write_rows(sheet, listing.get("items") or [], columns, header_row)
    total_row = last + 1
    sheet.cell(row=total_row, column=1, value=f"TOTAL ({listing.get('total')})")
    amt_idx = columns.index("amount") + 1 if "amount" in columns else 1
    amt_cell = sheet.cell(row=total_row, column=amt_idx, value=float(listing.get("total_amount") or 0))
    amt_cell.number_format = "#,##0.00"
    _excel_total_row(sheet, total_row, len(columns))
    _excel_footer(sheet, total_row, len(columns),
                  left_text=f"Filtered Amount: {_money(listing.get('total_amount'))}",
                  right_text=f"{listing.get('total')} record(s)")
    _excel_page_setup(sheet)
    output = io.BytesIO()
    workbook.save(output)
    return output.getvalue()


def export_listing_pdf(kind: str, listing: dict[str, Any], institution: Any = None) -> bytes:
    label = LISTING_LABELS.get(kind, "REGISTER")
    spec = LISTING_COLUMNS.get(kind, LISTING_COLUMNS["transactions"])
    pdf = _PdfBuilder(width=842, height=595)
    pdf.new_page()
    content_y = _header(pdf, institution, label, f"{listing.get('total')} records · {_money(listing.get('total_amount'))}")
    pdf.watermark()
    total_width = sum(w for _, _, w in spec)
    scale = min(1.0, 806 / total_width) if total_width else 1.0
    columns = [(label_, int(width * scale)) for _, label_, width in spec]
    keys = [key for key, _, _ in spec]
    y = content_y

    def table_header(current_y: float) -> float:
        x = 18
        for heading, width in columns:
            pdf.text(heading, x, current_y, 7, bold=True)
            x += width
        pdf.line(18, current_y - 4, 18 + sum(w for _, w in columns), current_y - 4)
        return current_y - 16

    y = table_header(y)
    page_no = 1
    for row in listing.get("items") or []:
        if y < 70:
            pdf.right_text(f"Page {page_no}", 824, 34, 8)
            pdf.new_page()
            page_no += 1
            y = _header(pdf, institution, f"{label} (CONT.)", "")
            pdf.watermark()
            y = table_header(y)
        x = 18
        for (_, width), key in zip(columns, keys):
            value = row.get(key)
            text = f"{float(value or 0):,.2f}" if isinstance(value, (int, float)) and not isinstance(value, bool) else _pdf_text(value)
            pdf.text(text[: max(6, int(width / 4.2))], x, y, 6.6)
            x += width
        pdf.line(18, y - 3, 18 + sum(w for _, w in columns), y - 3)
        y -= 14
    pdf.line(18, 56, 380, 56)
    pdf.line(420, 56, 782, 56)
    pdf.text("Prepared By", 18, 46, 8)
    pdf.text("Authorised Signatory", 420, 46, 8)
    _powered_by_footer(pdf)
    pdf.right_text(f"Page {page_no}", 824, 34, 8)
    return pdf.build()


def export_report_excel(data: dict[str, Any]) -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Report"
    cols = data.get("columns") or []
    labels = [c.get("label", c.get("key", "")) for c in cols]
    keys = [c.get("key", "") for c in cols]
    header_row = _style_sheet(
        sheet, f"{data.get('institution_name') or 'Student Expenses'} — {data.get('report_type', 'report').replace('_', ' ').title()}",
        [f"Period: {data.get('date_from')} to {data.get('date_to')}",
         f"Records: {data.get('total_rows')}", f"Generated: {tenant_now().strftime('%d-%m-%Y %H:%M')}"],
        labels, [18] * len(labels),
    )
    last = _write_rows(sheet, data.get("rows") or [], keys, header_row)
    totals = data.get("totals") or {}
    if totals:
        total_row = last + 1
        for column_index, key in enumerate(keys, start=1):
            cell = sheet.cell(row=total_row, column=column_index, value=totals.get(key))
            if isinstance(totals.get(key), (int, float)):
                cell.number_format = "#,##0.00"
        _excel_total_row(sheet, total_row, len(keys))
        sheet.cell(row=total_row, column=1, value="TOTAL")
        _excel_footer(sheet, total_row, max(1, len(keys)))
    else:
        _excel_footer(sheet, last, max(1, len(keys)))
    _excel_page_setup(sheet)
    output = io.BytesIO()
    workbook.save(output)
    return output.getvalue()


def export_report_pdf(data: dict[str, Any], institution: Any = None) -> bytes:
    pdf = _PdfBuilder(width=842, height=595)
    pdf.new_page()
    title = f"STUDENT EXPENSES — {str(data.get('report_type') or 'REPORT').replace('_', ' ').upper()}"
    content_y = _header(pdf, institution, title, f"{data.get('date_from')} to {data.get('date_to')} · {data.get('total_rows')} records")
    pdf.watermark()
    cols = data.get("columns") or []
    labels = [c.get("label", "") for c in cols]
    keys = [c.get("key", "") for c in cols]
    col_width = int(806 / max(1, len(cols)))
    columns = [(label, col_width) for label in labels]
    y = content_y

    def table_header(current_y: float) -> float:
        x = 18
        for heading, width in columns:
            pdf.text(heading, x, current_y, 7, bold=True)
            x += width
        pdf.line(18, current_y - 4, 18 + sum(w for _, w in columns), current_y - 4)
        return current_y - 16

    y = table_header(y)
    page_no = 1
    for row in data.get("rows") or []:
        if y < 70:
            pdf.right_text(f"Page {page_no}", 824, 34, 8)
            pdf.new_page()
            page_no += 1
            y = _header(pdf, institution, f"{title} (CONT.)", "")
            pdf.watermark()
            y = table_header(y)
        x = 18
        for (_, width), key in zip(columns, keys):
            value = row.get(key)
            text = f"{float(value or 0):,.2f}" if isinstance(value, (int, float)) and not isinstance(value, bool) else _pdf_text(value)
            pdf.text(text[: max(6, int(width / 4.2))], x, y, 6.6)
            x += width
        pdf.line(18, y - 3, 18 + sum(w for _, w in columns), y - 3)
        y -= 14
    totals = data.get("totals") or {}
    if totals:
        y -= 4
        x = 18
        for (_, width), key in zip(columns, keys):
            value = totals.get(key)
            if value is not None:
                pdf.text(_money(value), x, y, 7, bold=True)
            x += width
    pdf.line(18, 56, 380, 56)
    pdf.line(420, 56, 782, 56)
    pdf.text("Prepared By", 18, 46, 8)
    pdf.text("Authorised Signatory", 420, 46, 8)
    _powered_by_footer(pdf)
    pdf.right_text(f"Page {page_no}", 824, 34, 8)
    return pdf.build()


def _receipt_pdf(kind_label: str, ref_no: str, date_value: Any, student: dict, amount: float,
                 lines: list[tuple[str, Any]], institution: Any, extra_items: list[dict] | None = None) -> bytes:
    pdf = _PdfBuilder(width=595, height=842)
    pdf.new_page()
    y = _header(pdf, institution, kind_label.upper(), f"{ref_no} · {date_value}", date_value)
    pdf.watermark()
    fields = [
        ("Student", student.get("student_name") or student.get("name") or ""),
        ("Admission No", student.get("admission_no") or ""),
        ("Department", student.get("department") or ""),
    ] + lines
    for label, value in fields:
        pdf.text(f"{label}:", 18, y, 9, bold=True)
        pdf.text(_pdf_text(value), 150, y, 9)
        y -= 16
    y -= 6
    if extra_items:
        headers = (("Item", 230), ("Qty", 60), ("Rate", 80), ("Amount", 110))
        x = 18
        for heading, width in headers:
            pdf.text(heading, x, y, 7, bold=True)
            x += width
        pdf.line(18, y - 4, 18 + sum(w for _, w in headers), y - 4)
        y -= 16
        for line in extra_items:
            values = (line.get("item_name") or "", f"{float(line.get('quantity') or 0):,.2f}",
                      _money(line.get("rate", line.get("unit_price"))), _money(line.get("amount")))
            x = 18
            for (_, width), text in zip(headers, values):
                pdf.text(_pdf_text(text)[: max(6, int(width / 4.2))], x, y, 8)
                x += width
            y -= 14
        y -= 8
    pdf.text("Amount:", 18, y, 10, bold=True)
    pdf.text(_money(amount), 150, y, 10, bold=True)
    y -= 40
    pdf.line(18, y, 220, y)
    pdf.line(340, y, 560, y)
    y -= 12
    pdf.text("Prepared By", 18, y, 8)
    pdf.text("Authorised Signatory", 340, y, 8)
    _powered_by_footer(pdf)
    return pdf.build()


def export_deposit_receipt_pdf(deposit: dict[str, Any], institution: Any) -> bytes:
    return _receipt_pdf(
        "STUDENT DEPOSIT RECEIPT", str(deposit.get("receipt_number") or ""), deposit.get("payment_date"),
        deposit, float(deposit.get("amount") or 0),
        [("Category", deposit.get("category_name")), ("Deposit Type", deposit.get("deposit_type")),
         ("Payment Mode", deposit.get("payment_mode")), ("Reference", deposit.get("transaction_reference")),
         ("Status", deposit.get("status"))],
        institution,
    )


def export_transaction_receipt_pdf(txn: dict[str, Any], institution: Any) -> bytes:
    return _receipt_pdf(
        f"STUDENT {txn.get('transaction_type') or 'EXPENSE'} RECEIPT", str(txn.get("transaction_no") or ""),
        txn.get("txn_date"), txn, float(txn.get("amount") or 0),
        [("Category", txn.get("category_name")), ("Payment Mode", f"{txn.get('payment_mode')} ({txn.get('payment_status')})"),
         ("Hostel", txn.get("hostel_name")), ("Room / Bed", f"{txn.get('room_number') or '-'} / {txn.get('bed_number') or '-'}"),
         ("Narration", txn.get("narration")), ("Status", txn.get("status"))],
        institution, txn.get("items") or [],
    )


def export_payback_receipt_pdf(payback: dict[str, Any], institution: Any) -> bytes:
    return _receipt_pdf(
        "STUDENT PAYBACK RECEIPT", str(payback.get("refund_no") or ""), payback.get("refund_date"),
        payback, float(payback.get("amount") or 0),
        [("Refund Category", payback.get("refund_category")), ("Original Reference", payback.get("original_reference")),
         ("Approval", payback.get("approval_status")), ("Refund Status", payback.get("refund_status")),
         ("Payment Mode", payback.get("payment_mode")), ("Bank Reference", payback.get("bank_reference")),
         ("Reason", payback.get("reason"))],
        institution,
    )
