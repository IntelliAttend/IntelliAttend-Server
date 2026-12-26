"""Stores exports: document registers, invoices and reports to Excel / PDF."""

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
    _institution_name,
    _money,
    _pdf_text,
    _PdfBuilder,
    _powered_by_footer,
    style_branded_sheet_from_meta,
)

DOCUMENT_COLUMNS: tuple[tuple[str, str, int], ...] = (
    ("document_no", "Document No", 16),
    ("document_label", "Type", 15),
    ("document_date", "Date", 12),
    ("party_name", "Party", 22),
    ("location_name", "Location", 18),
    ("total_quantity", "Quantity", 12),
    ("total_amount", "Amount", 14),
    ("status", "Status", 12),
)


def _style_sheet(sheet: Any, title: str, meta: list[str], columns: list[str],
                 widths: list[int]) -> int:
    """Shared branded layout (Ledger reference) — see accounts.exports."""
    return style_branded_sheet_from_meta(sheet, title, meta, columns, widths)


def _write_rows(sheet: Any, rows: list[dict], columns: list[str], start_row: int) -> int:
    row_index = start_row
    for row in rows:
        row_index += 1
        for column_index, key in enumerate(columns, start=1):
            value = row.get(key)
            if key in {"document_date", "date"} and value:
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
            if key in {"document_date", "date"} and value:
                cell.number_format = "dd-mm-yyyy"
            if isinstance(value, float):
                cell.number_format = "#,##0.00"
    return row_index


def export_store_documents_excel(listing: dict[str, Any]) -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Store Documents"
    columns = [key for key, _, _ in DOCUMENT_COLUMNS]
    widths = [width for _, _, width in DOCUMENT_COLUMNS]
    header_row = _style_sheet(
        sheet,
        f"{listing.get('institution_name') or 'IntelliAttend'} — Stores Register",
        [
            f"Filtered records: {listing.get('total')}",
            f"Filtered amount: {_money(listing.get('total_amount'))}",
            f"Generated: {tenant_now().strftime('%d-%m-%Y %H:%M')}",
        ],
        [label for _, label, _ in DOCUMENT_COLUMNS],
        widths,
    )
    last = _write_rows(sheet, listing.get("items") or [], columns, header_row)
    total_row = last + 1
    amount_cell = sheet.cell(row=total_row, column=7, value=float(listing.get("total_amount") or 0))
    amount_cell.number_format = "#,##0.00"
    sheet.cell(row=total_row, column=1, value=f"TOTAL ({listing.get('total')})")
    _excel_total_row(sheet, total_row, len(columns))
    _excel_footer(sheet, total_row, len(columns),
                  left_text=f"Filtered Amount: {_money(listing.get('total_amount'))}",
                  right_text=f"{listing.get('total')} record(s)")
    _excel_page_setup(sheet)
    output = io.BytesIO()
    workbook.save(output)
    return output.getvalue()


def _document_header(pdf: _PdfBuilder, institution: Any, document: dict[str, Any]) -> str:
    subtitle = (
        f"{document.get('document_label')} {document.get('document_no')} · {document.get('document_date')} · "
        f"{document.get('status')}"
    )
    y = _header(pdf, institution, str(document.get("document_label") or "STORE DOCUMENT").upper(), subtitle)
    pdf.watermark()
    pdf.text(f"Party: {document.get('party_name') or 'N/A'}", 18, y, 8)
    y -= 13
    pdf.text(f"Location: {document.get('location_name') or 'N/A'}", 18, y, 8)
    pdf.text(f"Invoice No: {document.get('invoice_no') or 'N/A'}", 250, y, 8)
    pdf.text(f"Payment: {document.get('payment_mode')} ({document.get('payment_status')})", 480, y, 8)
    return y - 30


def export_store_documents_pdf(listing: dict[str, Any], institution: Any = None) -> bytes:
    pdf = _PdfBuilder(width=842, height=595)
    pdf.new_page()
    content_y = _header(pdf, institution, "STORES REGISTER", f"{listing.get('total')} records · {_money(listing.get('total_amount'))}")
    pdf.watermark()
    columns = (
        ("Document", 84), ("Type", 82), ("Date", 60), ("Party", 150),
        ("Location", 110), ("Quantity", 66), ("Amount", 80), ("Status", 66),
    )
    keys = ("document_no", "document_label", "document_date", "party_name",
            "location_name", "total_quantity", "total_amount", "status")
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
            y = _header(pdf, institution, "STORES REGISTER (CONT.)", "")
            pdf.watermark()
            y = table_header(y)
        x = 18
        for (_, width), key in zip(columns, keys):
            value = row.get(key)
            value = f"{float(value or 0):,.2f}" if key in {"total_quantity", "total_amount"} else _pdf_text(value)
            pdf.text(value[: max(6, int(width / 4.2))], x, y, 6.6)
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


def export_store_document_pdf(document: dict[str, Any], institution: Any) -> bytes:
    """Single-document invoice/receipt PDF (A4 landscape)."""
    pdf = _PdfBuilder(width=842, height=595)
    pdf.new_page()
    y = _document_header(pdf, institution, document)
    pdf.watermark()
    columns = (
        ("Item", 220), ("Batch", 90), ("Qty", 70), ("Rate", 90),
        ("Discount", 90), ("Tax", 90), ("Amount", 110),
    )
    x = 18
    for heading, width in columns:
        pdf.text(heading, x, y, 7, bold=True)
        x += width
    pdf.line(18, y - 4, 18 + sum(w for _, w in columns), y - 4)
    y -= 16
    page_no = 1
    for line in document.get("items") or []:
        if y < 110:
            pdf.right_text(f"Page {page_no}", 824, 100, 8)
            pdf.new_page()
            page_no += 1
            y = _document_header(pdf, institution, document)
            pdf.watermark()
            x = 18
            for heading, width in columns:
                pdf.text(heading, x, y, 7, bold=True)
                x += width
            pdf.line(18, y - 4, 18 + sum(w for _, w in columns), y - 4)
            y -= 16
        values = (
            f"{line.get('item_code') or ''} — {line.get('item_name') or ''}",
            line.get("batch_no") or "DEFAULT",
            f"{float(line.get('quantity') or 0):,.2f}",
            _money(line.get("rate")),
            _money(line.get("discount")),
            _money(line.get("tax")),
            _money(line.get("amount")),
        )
        x = 18
        for (_, width), value in zip(columns, values):
            pdf.text(_pdf_text(value)[: max(6, int(width / 4.2))], x, y, 6.8)
            x += width
        pdf.line(18, y - 3, 18 + sum(w for _, w in columns), y - 3)
        y -= 15
    y -= 6
    x = 18 + sum(w for _, w in columns) - 220
    pdf.text(f"Total Quantity: {float(document.get('total_quantity') or 0):,.2f}", x, y, 9, bold=True)
    y -= 15
    pdf.text(f"Total Amount: {_money(document.get('total_amount'))}", x, y, 10, bold=True)
    if document.get("narration"):
        y -= 16
        pdf.text(f"Narration: {document.get('narration')}", 18, y, 8)
    pdf.line(18, 56, 380, 56)
    pdf.line(420, 56, 782, 56)
    pdf.text("Prepared By", 18, 46, 8)
    pdf.text("Authorised Signatory", 420, 46, 8)
    _powered_by_footer(pdf)
    pdf.right_text(f"Page {page_no}", 824, 34, 8)
    return pdf.build()


def export_store_report_excel(data: dict[str, Any]) -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = str(data.get("title") or "Report")[:31]
    columns = list(data.get("columns") or [])
    filters = data.get("filters") or {}
    header_row = _style_sheet(
        sheet,
        f"{data.get('institution_name') or 'IntelliAttend'} — {data.get('title')}",
        [
            f"Period: {filters.get('date_from')} to {filters.get('date_to')}   Branch: {filters.get('branch') or 'All'}",
            f"Generated: {str(data.get('generated_at'))[:19].replace('T', ' ')}",
        ],
        [column.replace("_", " ").title() for column in columns],
        [18] * max(1, len(columns)),
    )
    last = _write_rows(sheet, data.get("rows") or [], columns, header_row)
    summary = data.get("summary") or {}
    footer_after = last
    if summary:
        row_index = last + 2
        sheet.cell(row=row_index, column=1, value="SUMMARY").font = Font(bold=True)
        for key, value in summary.items():
            row_index += 1
            sheet.cell(row=row_index, column=1, value=key.replace("_", " ").title()).font = Font(bold=True, size=9)
            cell = sheet.cell(row=row_index, column=2, value=value)
            if isinstance(value, (int, float)):
                cell.number_format = "#,##0.00"
        footer_after = row_index
    _excel_footer(sheet, footer_after, max(1, len(columns)))
    _excel_page_setup(sheet)
    output = io.BytesIO()
    workbook.save(output)
    return output.getvalue()


def export_store_report_pdf(data: dict[str, Any], institution: Any = None) -> bytes:
    pdf = _PdfBuilder(width=842, height=595)
    pdf.new_page()
    filters = data.get("filters") or {}
    subtitle = (
        f"Period: {filters.get('date_from')} to {filters.get('date_to')}   "
        f"Branch: {filters.get('branch') or 'All'}"
    )
    content_y = _header(pdf, institution, str(data.get("title") or "STORE REPORT").upper(), subtitle)
    pdf.watermark()
    columns = list(data.get("columns") or [])
    rows = data.get("rows") or []
    if not columns:
        pdf.text("No columns for this report.", 18, content_y, 9)
        _powered_by_footer(pdf)
        return pdf.build()
    available = 806
    width = max(60, available // len(columns))
    y = content_y

    def table_header(current_y: float) -> float:
        x = 18
        for column in columns:
            pdf.text(column.replace("_", " ").title(), x, current_y, 7, bold=True)
            x += width
        pdf.line(18, current_y - 4, 18 + width * len(columns), current_y - 4)
        return current_y - 16

    y = table_header(y)
    page_no = 1
    for row in rows:
        if y < 70:
            pdf.right_text(f"Page {page_no}", 824, 34, 8)
            pdf.new_page()
            page_no += 1
            y = _header(pdf, institution, str(data.get("title") or "STORE REPORT").upper() + " (CONT.)", subtitle)
            pdf.watermark()
            y = table_header(y)
        x = 18
        for column in columns:
            value = row.get(column)
            text = f"{float(value):,.2f}" if isinstance(value, (int, float)) else _pdf_text(value)
            pdf.text(text[: max(6, int(width / 4.2))], x, y, 6.6)
            x += width
        pdf.line(18, y - 3, 18 + width * len(columns), y - 3)
        y -= 14
    summary = data.get("summary") or {}
    if summary:
        y -= 8
        for key, value in summary.items():
            label = key.replace("_", " ").title()
            text = f"{float(value):,.2f}" if isinstance(value, (int, float)) else str(value)
            pdf.text(f"{label}: {text}", 18, y, 8, bold=True)
            y -= 12
    pdf.line(18, 56, 380, 56)
    pdf.line(420, 56, 782, 56)
    pdf.text("Prepared By", 18, 46, 8)
    pdf.text("Authorised Signatory", 420, 46, 8)
    _powered_by_footer(pdf)
    pdf.right_text(f"Page {page_no}", 824, 34, 8)
    return pdf.build()
