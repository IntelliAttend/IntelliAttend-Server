"""Voucher exports generated from the same rows the Manage Vouchers grid uses.

Excel uses openpyxl (already a project dependency). PDFs are written with a
small dependency-free A4 PDF builder so no extra runtime package is required.
No export writes to the database — it only serialises the filtered result.
"""

from __future__ import annotations

import io
from datetime import date, datetime
from typing import Any, Iterable

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

REGISTER_COLUMNS: tuple[tuple[str, str, int], ...] = (
    ("voucher_no", "Voucher Number", 16),
    ("voucher_date", "Date", 13),
    ("party_name", "Student / Party", 24),
    ("voucher_type", "Transaction Type", 16),
    ("debit_account_name", "Debit Account", 28),
    ("credit_account_name", "Credit Account", 28),
    ("total_debit", "Amount", 15),
    ("description", "Remarks", 32),
    ("payment_mode", "Payment Mode", 16),
    ("cheque_no", "Cheque Number", 16),
    ("cheque_date", "Cheque Date", 13),
    ("bank_name", "Bank Name", 22),
    ("status", "Status", 16),
)

BLUE = "1565C0"
NAVY = "0F172A"
LIGHT = "F1F5F9"
WHITE = "FFFFFF"
BORDER = "CBD5E1"


def _cell(value: Any, key: str) -> Any:
    if value is None:
        return ""
    if key in {"voucher_date", "cheque_date"} and isinstance(value, str):
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            return value
    if key == "total_debit":
        return float(value or 0)
    if isinstance(value, str):
        return value.replace("_", " ").title() if key in {"voucher_type", "status", "payment_mode"} else value
    return value


def _institution_name(institution: Any) -> str:
    if institution is None:
        return "IntelliAttend"
    return getattr(institution, "display_name", None) or getattr(institution, "name", None) or "IntelliAttend"


def export_vouchers_excel(
    rows: list[dict[str, Any]],
    institution: Any,
    filters: dict[str, Any],
) -> bytes:
    workbook = Workbook()
    workbook.creator = "IntelliAttend Accounts"
    workbook.created = datetime.now()
    sheet = workbook.active
    sheet.title = "Manage Vouchers"
    sheet.freeze_panes = "A4"
    sheet.page_setup.orientation = "landscape"
    sheet.page_setup.fitToWidth = 1

    filter_text = "   |   ".join(
        f"{key.replace('_', ' ').title()}: {value}"
        for key, value in filters.items()
        if value not in (None, "", 0) and key not in {"page", "page_size", "sort_by", "sort_dir"}
    ) or f"All vouchers — {len(rows)} records"

    sheet.merge_cells(start_row=1, start_column=1, end_row=1, end_column=len(REGISTER_COLUMNS))
    title = sheet.cell(row=1, column=1, value=f"{_institution_name(institution)} — Voucher Register")
    title.font = Font(bold=True, size=14, color=WHITE)
    title.fill = PatternFill("solid", fgColor=BLUE)
    title.alignment = Alignment(vertical="center")
    sheet.row_dimensions[1].height = 28

    sheet.merge_cells(start_row=2, start_column=1, end_row=2, end_column=len(REGISTER_COLUMNS))
    subtitle = sheet.cell(row=2, column=1, value=filter_text)
    subtitle.font = Font(size=9, color="475569")
    sheet.row_dimensions[2].height = 18

    thin = Side(style="thin", color=BORDER)
    for index, (_, heading, width) in enumerate(REGISTER_COLUMNS, start=1):
        cell = sheet.cell(row=3, column=index, value=heading)
        cell.font = Font(bold=True, size=9, color=WHITE)
        cell.fill = PatternFill("solid", fgColor=NAVY)
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = Border(bottom=thin)
        sheet.column_dimensions[get_column_letter(index)].width = width
    sheet.row_dimensions[3].height = 26

    for row_index, row in enumerate(rows, start=4):
        for column_index, (key, _, _) in enumerate(REGISTER_COLUMNS, start=1):
            cell = sheet.cell(row=row_index, column=column_index, value=_cell(row.get(key), key))
            cell.font = Font(size=9)
            cell.alignment = Alignment(
                vertical="center",
                wrap_text=key in {"party_name", "description", "debit_account_name", "credit_account_name"},
            )
            cell.border = Border(bottom=Side(style="hair", color=BORDER))
            if row_index % 2 == 1:
                cell.fill = PatternFill("solid", fgColor=LIGHT)
            if key == "total_debit":
                cell.number_format = '#,##0.00'
                cell.alignment = Alignment(horizontal="right", vertical="center")
            if key in {"voucher_date", "cheque_date"} and isinstance(cell.value, date):
                cell.number_format = "dd-mm-yyyy"

    total_row = 4 + len(rows)
    sheet.cell(row=total_row, column=7, value=sum(float(row.get("total_debit") or 0) for row in rows))
    sheet.cell(row=total_row, column=7).number_format = '#,##0.00'
    sheet.cell(row=total_row, column=7).font = Font(bold=True)
    sheet.cell(row=total_row, column=7).fill = PatternFill("solid", fgColor="E2E8F0")

    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _pdf_text(value: Any) -> str:
    text = str(value if value is not None else "—")
    text = text.replace("₹", "Rs.").replace("’", "'").replace("–", "-")
    text = "".join(char if 32 <= ord(char) < 127 else "?" for char in text)
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _money(value: Any) -> str:
    return f"Rs. {float(value or 0):,.2f}"


_ONES = (
    "Zero", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine",
    "Ten", "Eleven", "Twelve", "Thirteen", "Fourteen", "Fifteen", "Sixteen",
    "Seventeen", "Eighteen", "Nineteen",
)
_TENS = ("", "", "Twenty", "Thirty", "Forty", "Fifty", "Sixty", "Seventy", "Eighty", "Ninety")


def _below_hundred(value: int) -> str:
    if value < 20:
        return _ONES[value]
    return " ".join(part for part in (_TENS[value // 10], _ONES[value % 10] if value % 10 else "") if part)


def _below_thousand(value: int) -> str:
    hundred, rest = divmod(value, 100)
    return " ".join(
        part for part in (f"{_ONES[hundred]} Hundred" if hundred else "", _below_hundred(rest) if rest else "")
        if part
    )


def amount_in_words(amount: Any) -> str:
    value = round(abs(float(amount or 0)) * 100)
    rupees, paise = divmod(value, 100)
    parts: list[str] = []
    crore, remainder = divmod(rupees, 10000000)
    lakh, remainder = divmod(remainder, 100000)
    thousand, remainder = divmod(remainder, 1000)
    if crore:
        parts.append(f"{_below_thousand(crore)} Crore")
    if lakh:
        parts.append(f"{_below_thousand(lakh)} Lakh")
    if thousand:
        parts.append(f"{_below_thousand(thousand)} Thousand")
    if remainder:
        parts.append(_below_thousand(remainder))
    rupees_text = " ".join(parts) or "Zero"
    paise_text = f" and {_below_hundred(paise)} Paise" if paise else ""
    return f"Rupees {rupees_text}{paise_text} Only"


class _PdfBuilder:
    """Minimal text/line PDF writer for one or more A4 pages."""

    def __init__(self, width: float = 842, height: float = 595):
        self.width = width
        self.height = height
        self.pages: list[list[str]] = []

    def new_page(self) -> None:
        self.pages.append([])

    def text(
        self,
        value: Any,
        x: float,
        y: float,
        size: float = 9,
        bold: bool = False,
    ) -> None:
        font = "F2" if bold else "F1"
        self.pages[-1].append(
            f"BT 0 0 0 rg /{font} {size} Tf 1 0 0 1 {x:.2f} {y:.2f} Tm ({_pdf_text(value)}) Tj ET"
        )

    def right_text(
        self,
        value: Any,
        right: float,
        y: float,
        size: float = 9,
        bold: bool = False,
    ) -> None:
        width = len(str(value if value is not None else "")) * size * 0.56
        self.text(value, max(12.0, right - width), y, size, bold)

    def line(self, x1: float, y1: float, x2: float, y2: float) -> None:
        self.pages[-1].append(
            f"0.6 w 0.75 0.78 0.82 RG {x1:.2f} {y1:.2f} m {x2:.2f} {y2:.2f} l S"
        )

    def band(self, y: float, height: float) -> None:
        self.pages[-1].append(
            f"q 0.09 0.40 0.76 rg 0 {y:.2f} {self.width:.2f} {height:.2f} re f Q"
        )

    def build(self) -> bytes:
        page_numbers = [5 + index * 2 for index in range(len(self.pages))]
        objects: list[str] = [
            "<< /Type /Catalog /Pages 2 0 R >>",
            f"<< /Type /Pages /Kids [{' '.join(f'{number} 0 R' for number in page_numbers)}] /Count {len(self.pages)} >>",
            "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
            "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>",
        ]
        for index, content in enumerate(self.pages):
            objects.append(
                f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {self.width:.2f} {self.height:.2f}] "
                f"/Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> /Contents {6 + index * 2} 0 R >>"
            )
            stream = "\n".join(content)
            objects.append(f"<< /Length {len(stream.encode('latin-1', 'replace'))} >>\nstream\n{stream}\nendstream")

        output = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offsets = [0]
        for number, body in enumerate(objects, start=1):
            offsets.append(len(output))
            output.extend(f"{number} 0 obj\n{body}\nendobj\n".encode("latin-1", "replace"))
        xref = len(output)
        output.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
        for offset in offsets[1:]:
            output.extend(f"{offset:010d} 00000 n \n".encode())
        output.extend(
            f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
        )
        return bytes(output)


def _header(pdf: _PdfBuilder, institution: Any, title: str, subtitle: str) -> None:
    pdf.band(pdf.height - 42, 42)
    pdf.text(_institution_name(institution), 18, pdf.height - 18, 15, bold=True)
    if subtitle:
        pdf.text(subtitle, 18, pdf.height - 31, 8)
    pdf.right_text(title, pdf.width - 18, pdf.height - 18, 11, bold=True)


def export_vouchers_pdf(
    rows: list[dict[str, Any]],
    institution: Any,
    filters: dict[str, Any],
) -> bytes:
    pdf = _PdfBuilder(width=842, height=595)
    pdf.new_page()
    counts = len(rows)
    subtitle = "   ".join(
        f"{key.replace('_', ' ').title()}: {value}"
        for key, value in filters.items()
        if value not in (None, "", 0) and key not in {"page", "page_size", "sort_by", "sort_dir"}
    )
    columns = (
        ("No", "voucher_no", 64),
        ("Date", "voucher_date", 58),
        ("Party", "party_name", 105),
        ("Type", "voucher_type", 62),
        ("Debit", "debit_account_name", 110),
        ("Credit", "credit_account_name", 110),
        ("Amount", "total_debit", 70),
        ("Mode", "payment_mode", 62),
        ("Chq No", "cheque_no", 56),
        ("Chq Date", "cheque_date", 56),
        ("Status", "status", 67),
    )
    per_page = 20
    chunks = [rows[i : i + per_page] for i in range(0, len(rows), per_page)] or [[]]
    for page_index, chunk in enumerate(chunks):
        if page_index:
            pdf.new_page()
        _header(
            pdf,
            institution,
            "VOUCHER REGISTER",
            (f"{subtitle}   |   " if subtitle else "") + f"{counts} record(s)",
        )
        top = pdf.height - 58
        x = 18
        for heading, _, width in columns:
            pdf.text(heading, x, top, 7.5, bold=True)
            x += width
        pdf.line(18, top - 4, pdf.width - 18, top - 4)
        y = top - 15
        for row in chunk:
            x = 18
            for _, key, width in columns:
                value = row.get(key)
                if key == "total_debit":
                    value = _money(value)
                elif key == "voucher_type":
                    value = str(value or "").replace("_", " ")
                text = _pdf_text(value)
                if len(text) > int(width / 4):
                    text = text[: int(width / 4) - 1] + "."
                pdf.text(text, x, y, 7)
                x += width
            pdf.line(18, y - 5, pdf.width - 18, y - 5)
            y -= 13
        pdf.text(f"Page {page_index + 1} of {len(chunks)}", 18, 22, 7)
        pdf.right_text("System generated from the Accounts ledger", pdf.width - 18, 22, 7)
    return pdf.build()


def voucher_pdf(voucher: dict[str, Any], institution: Any) -> bytes:
    pdf = _PdfBuilder(width=595, height=842)
    pdf.new_page()
    voucher_title = (
        "FUEL PAYMENT VOUCHER"
        if voucher.get("source_domain") == "FUEL_ENTRY"
        else "VOUCHER"
    )
    _header(pdf, institution, voucher_title, f"{voucher.get('voucher_no', '')}  |  {voucher.get('voucher_date', '')}")
    y = pdf.height - 66
    pdf.text(_money(voucher.get("total_debit")), 20, y, 18, bold=True)
    y -= 18
    pdf.text(f"Amount in words: {voucher.get('amount_in_words', '')}", 20, y, 8)
    y -= 22

    details: Iterable[tuple[str, Any]] = (
        ("Voucher Number", voucher.get("voucher_no")),
        ("Transaction Type", str(voucher.get("voucher_type") or "").replace("_", " ")),
        ("Voucher Date", voucher.get("voucher_date")),
        ("Status", voucher.get("status")),
        ("Student / Party", voucher.get("party_name")),
        ("Payment To", voucher.get("party_name")),
        ("Debit Account", voucher.get("debit_account_name")),
        ("Credit Account", voucher.get("credit_account_name")),
        ("Head of Account", voucher.get("head_name")),
        ("Payment Mode", voucher.get("payment_mode")),
        ("Cash / Bank Account", voucher.get("bank_account_name")),
        ("Cheque Number", voucher.get("cheque_no")),
        ("Cheque Date", voucher.get("cheque_date")),
        ("Bank Name", voucher.get("bank_name")),
        *(
            (
                ("Vehicle Number", vehicle.get("vehicle_number")),
                ("Vehicle Name", vehicle.get("vehicle_name")),
                ("Vehicle Type", vehicle.get("vehicle_type")),
                ("Expense Category", vehicle.get("category_label") or vehicle.get("category")),
                ("Driver", vehicle.get("driver_name")),
            )
            if (vehicle := voucher.get("vehicle"))
            else ()
        ),
        *(
            (
                ("Vehicle Number", fuel.get("vehicle_number")),
                ("Vehicle Name", fuel.get("vehicle_name")),
                ("Fuel Type", fuel.get("fuel_type")),
                ("Fuel Station", fuel.get("fuel_station")),
                ("Fuel Qty (L)", fuel.get("quantity_litres")),
                ("Rate per Litre", fuel.get("rate_per_litre")),
                ("Previous Reading", fuel.get("previous_reading")),
                ("Current Reading", fuel.get("current_reading")),
                (
                    "Consumption (km/L)",
                    fuel.get("consumption_per_litre"),
                ),
            )
            if (fuel := voucher.get("fuel"))
            else ()
        ),
        ("Remarks / Narration", voucher.get("description")),
        ("Created By", voucher.get("created_by_name") or voucher.get("created_by")),
        ("Created Date", voucher.get("created_at")),
        ("Last Modified By", voucher.get("updated_by")),
        ("Last Modified Date", voucher.get("updated_at")),
    )
    for label, value in details:
        if y < 120:
            pdf.new_page()
            _header(pdf, institution, voucher_title, str(voucher.get("voucher_no", "")))
            y = pdf.height - 66
        pdf.text(f"{label}:", 20, y, 8, bold=True)
        text = _pdf_text(value)
        pdf.text(text[:130], 175, y, 8)
        y -= 14

    y -= 8
    pdf.text("Debit / Credit entries", 20, y, 10, bold=True)
    y -= 16
    pdf.text("Account", 20, y, 8, bold=True)
    pdf.text("Head", 225, y, 8, bold=True)
    pdf.text("Debit", 410, y, 8, bold=True)
    pdf.text("Credit", 500, y, 8, bold=True)
    pdf.line(20, y - 4, 575, y - 4)
    y -= 16
    for line in voucher.get("lines", []):
        pdf.text(_pdf_text(line.get("account_name"))[:38], 20, y, 8)
        pdf.text(_pdf_text(line.get("head_name"))[:38], 225, y, 8)
        pdf.text(_money(line.get("debit")) if line.get("debit") else "-", 410, y, 8)
        pdf.text(_money(line.get("credit")) if line.get("credit") else "-", 500, y, 8)
        y -= 14
    pdf.line(20, y, 575, y)
    y -= 16
    pdf.text(f"Total: {_money(voucher.get('total_debit'))}", 410, y, 9, bold=True)

    signature_y = 90
    for x, label in ((30, "Prepared By"), (225, "Verified By"), (420, "Authorised Signatory")):
        pdf.line(x, signature_y + 8, x + 140, signature_y + 8)
        pdf.text(label, x, signature_y, 8)
    return pdf.build()


VEHICLE_EXPENSE_COLUMNS: tuple[tuple[str, str, int], ...] = (
    ("sno", "S.No", 6),
    ("voucher_no", "Voucher Number", 16),
    ("voucher_date", "Date", 12),
    ("vehicle_number", "Vehicle Number", 15),
    ("vehicle_name", "Vehicle Name", 20),
    ("party_name", "Payment To", 20),
    ("head_name", "Expense Account", 22),
    ("payment_mode", "Payment Mode", 15),
    ("bank_account_name", "Cash / Bank Account", 20),
    ("total_debit", "Amount", 14),
    ("description", "Narration", 30),
    ("created_by_name", "Created By", 18),
    ("status", "Status", 13),
)


def _vehicle_cell(value: Any, key: str) -> Any:
    if key in {"status", "payment_mode"} and isinstance(value, str):
        return value.replace("_", " ").title()
    return _cell(value, key)


def _vehicle_filter_text(filters: dict[str, Any], rows: list[dict[str, Any]]) -> str:
    return "   |   ".join(
        f"{key.replace('_', ' ').title()}: {value}"
        for key, value in filters.items()
        if value not in (None, "", 0)
        and key not in {"page", "page_size", "sort_by", "sort_dir"}
    ) or f"All vehicle expenses — {len(rows)} records"


def export_vehicle_expenses_excel(
    rows: list[dict[str, Any]],
    institution: Any,
    filters: dict[str, Any],
) -> bytes:
    workbook = Workbook()
    workbook.creator = "IntelliAttend Accounts"
    workbook.created = datetime.now()
    sheet = workbook.active
    sheet.title = "Vehicle Expenses"
    sheet.freeze_panes = "A4"
    sheet.page_setup.orientation = "landscape"
    sheet.page_setup.fitToWidth = 1

    count = len(VEHICLE_EXPENSE_COLUMNS)
    sheet.merge_cells(start_row=1, start_column=1, end_row=1, end_column=count)
    title = sheet.cell(
        row=1,
        column=1,
        value=f"{_institution_name(institution)} — Vehicle Expense Register",
    )
    title.font = Font(bold=True, size=14, color=WHITE)
    title.fill = PatternFill("solid", fgColor=BLUE)
    title.alignment = Alignment(vertical="center")
    sheet.row_dimensions[1].height = 28

    sheet.merge_cells(start_row=2, start_column=1, end_row=2, end_column=count)
    subtitle = sheet.cell(row=2, column=1, value=_vehicle_filter_text(filters, rows))
    subtitle.font = Font(size=9, color="475569")
    sheet.row_dimensions[2].height = 18

    thin = Side(style="thin", color=BORDER)
    for index, (_, heading, width) in enumerate(VEHICLE_EXPENSE_COLUMNS, start=1):
        cell = sheet.cell(row=3, column=index, value=heading)
        cell.font = Font(bold=True, size=9, color=WHITE)
        cell.fill = PatternFill("solid", fgColor=NAVY)
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = Border(bottom=thin)
        sheet.column_dimensions[get_column_letter(index)].width = width
    sheet.row_dimensions[3].height = 26

    for row_index, row in enumerate(rows, start=4):
        for column_index, (key, _, _) in enumerate(VEHICLE_EXPENSE_COLUMNS, start=1):
            value = row_index - 3 if key == "sno" else row.get(key)
            cell = sheet.cell(
                row=row_index, column=column_index, value=_vehicle_cell(value, key)
            )
            cell.font = Font(size=9)
            cell.alignment = Alignment(
                vertical="center",
                wrap_text=key
                in {
                    "vehicle_name",
                    "party_name",
                    "head_name",
                    "bank_account_name",
                    "description",
                },
            )
            cell.border = Border(bottom=Side(style="hair", color=BORDER))
            if row_index % 2 == 1:
                cell.fill = PatternFill("solid", fgColor=LIGHT)
            if key == "total_debit":
                cell.number_format = "#,##0.00"
                cell.alignment = Alignment(horizontal="right", vertical="center")
            if key == "voucher_date" and isinstance(cell.value, date):
                cell.number_format = "dd-mm-yyyy"
            if key == "sno":
                cell.alignment = Alignment(horizontal="center", vertical="center")

    output = io.BytesIO()
    workbook.save(output)
    return output.getvalue()


def export_vehicle_expenses_pdf(
    rows: list[dict[str, Any]],
    institution: Any,
    filters: dict[str, Any],
) -> bytes:
    pdf = _PdfBuilder(width=842, height=595)
    pdf.new_page()
    counts = len(rows)
    subtitle = _vehicle_filter_text(filters, rows)
    columns = (
        ("S.No", "sno", 24),
        ("Voucher No", "voucher_no", 58),
        ("Date", "voucher_date", 46),
        ("Vehicle No", "vehicle_number", 54),
        ("Vehicle Name", "vehicle_name", 66),
        ("Payment To", "party_name", 78),
        ("Expense Account", "head_name", 88),
        ("Mode", "payment_mode", 48),
        ("Cash / Bank", "bank_account_name", 78),
        ("Amount", "total_debit", 58),
        ("Narration", "description", 88),
        ("Created By", "created_by_name", 54),
        ("Status", "status", 50),
    )
    per_page = 19
    chunks = [rows[i : i + per_page] for i in range(0, len(rows), per_page)] or [[]]
    for page_index, chunk in enumerate(chunks):
        if page_index:
            pdf.new_page()
        _header(
            pdf,
            institution,
            "VEHICLE EXPENSE REGISTER",
            f"{subtitle}   |   {counts} record(s)",
        )
        top = pdf.height - 58
        x = 18
        for heading, _, width in columns:
            pdf.text(heading, x, top, 7, bold=True)
            x += width
        pdf.line(18, top - 4, 824, top - 4)
        y = top - 18
        for offset, row in enumerate(chunk, start=page_index * per_page + 1):
            x = 18
            for _, key, width in columns:
                value = offset if key == "sno" else row.get(key)
                if key == "total_debit":
                    value = _money(value)
                elif key in {"status", "payment_mode"}:
                    value = _pdf_text(value).replace("_", " ").title()
                else:
                    value = _pdf_text(value)
                limit = max(6, int(width / 4.1))
                pdf.text(value[:limit], x, y, 6.8)
                x += width
            pdf.line(18, y - 4, 824, y - 4)
            y -= 18
        pdf.text(
            f"Filtered total: {_money(sum(float(row.get('total_debit') or 0) for row in rows))}",
            18,
            34,
            9,
            bold=True,
        )
        pdf.right_text(f"Page {page_index + 1} of {len(chunks)}", 824, 34, 8)
    return pdf.build()


FUEL_ENTRY_COLUMNS: tuple[tuple[str, str, int], ...] = (
    ("sno", "S.No", 6),
    ("voucher_no", "Voucher No", 16),
    ("voucher_date", "Date", 12),
    ("vehicle_number", "Vehicle No", 15),
    ("party_name", "Payment To", 20),
    ("fuel_quantity", "Fuel Qty (L)", 12),
    ("total_debit", "Amount", 14),
    ("fuel_reading", "Reading", 12),
    ("payment_mode", "Payment Mode", 15),
    ("head_name", "Account", 22),
    ("description", "Narration", 30),
    ("created_by_name", "Created By", 18),
    ("status", "Status", 13),
)


def _fuel_filter_text(filters: dict[str, Any], rows: list[dict[str, Any]]) -> str:
    return "   |   ".join(
        f"{key.replace('_', ' ').title()}: {value}"
        for key, value in filters.items()
        if value not in (None, "", 0)
        and key not in {"page", "page_size", "sort_by", "sort_dir"}
    ) or f"All fuel entries — {len(rows)} records"


def export_fuel_entries_excel(
    rows: list[dict[str, Any]],
    institution: Any,
    filters: dict[str, Any],
) -> bytes:
    workbook = Workbook()
    workbook.creator = "IntelliAttend Accounts"
    workbook.created = datetime.now()
    sheet = workbook.active
    sheet.title = "Fuel Entry Register"
    sheet.freeze_panes = "A4"
    sheet.page_setup.orientation = "landscape"
    sheet.page_setup.fitToWidth = 1

    count = len(FUEL_ENTRY_COLUMNS)
    sheet.merge_cells(start_row=1, start_column=1, end_row=1, end_column=count)
    title = sheet.cell(
        row=1, column=1, value=f"{_institution_name(institution)} — Fuel Entry Register"
    )
    title.font = Font(bold=True, size=14, color=WHITE)
    title.fill = PatternFill("solid", fgColor=BLUE)
    title.alignment = Alignment(vertical="center")
    sheet.row_dimensions[1].height = 28

    sheet.merge_cells(start_row=2, start_column=1, end_row=2, end_column=count)
    subtitle = sheet.cell(row=2, column=1, value=_fuel_filter_text(filters, rows))
    subtitle.font = Font(size=9, color="475569")

    thin = Side(style="thin", color=BORDER)
    for index, (_, heading, width) in enumerate(FUEL_ENTRY_COLUMNS, start=1):
        cell = sheet.cell(row=3, column=index, value=heading)
        cell.font = Font(bold=True, size=9, color=WHITE)
        cell.fill = PatternFill("solid", fgColor=NAVY)
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = Border(bottom=thin)
        sheet.column_dimensions[get_column_letter(index)].width = width
    sheet.row_dimensions[3].height = 26

    for row_index, row in enumerate(rows, start=4):
        for column_index, (key, _, _) in enumerate(FUEL_ENTRY_COLUMNS, start=1):
            value = row_index - 3 if key == "sno" else row.get(key)
            cell = sheet.cell(row=row_index, column=column_index, value=_vehicle_cell(value, key))
            cell.font = Font(size=9)
            cell.alignment = Alignment(vertical="center", wrap_text=key in {"party_name", "head_name", "description"})
            cell.border = Border(bottom=Side(style="hair", color=BORDER))
            if row_index % 2 == 1:
                cell.fill = PatternFill("solid", fgColor=LIGHT)
            if key in {"total_debit", "fuel_quantity", "fuel_reading"}:
                cell.number_format = "#,##0.00"
                cell.alignment = Alignment(horizontal="right", vertical="center")
            if key == "voucher_date" and isinstance(cell.value, date):
                cell.number_format = "dd-mm-yyyy"

    totals_row = len(rows) + 4
    total_quantity = sum(float(row.get("fuel_quantity") or 0) for row in rows)
    total_amount = sum(float(row.get("total_debit") or 0) for row in rows)
    label = sheet.cell(row=totals_row, column=1, value="TOTAL")
    label.font = Font(bold=True, color=WHITE)
    label.fill = PatternFill("solid", fgColor=NAVY)
    quantity_cell = sheet.cell(row=totals_row, column=6, value=total_quantity)
    amount_cell = sheet.cell(row=totals_row, column=7, value=total_amount)
    for cell in (quantity_cell, amount_cell):
        cell.font = Font(bold=True, color=WHITE)
        cell.fill = PatternFill("solid", fgColor=NAVY)
        cell.number_format = "#,##0.00"
        cell.alignment = Alignment(horizontal="right", vertical="center")
    avg_cell = sheet.cell(
        row=totals_row,
        column=8,
        value=(total_amount / total_quantity) if total_quantity else 0,
    )
    avg_cell.font = Font(bold=True, color=WHITE)
    avg_cell.fill = PatternFill("solid", fgColor=NAVY)
    avg_cell.number_format = "#,##0.00"
    output = io.BytesIO()
    workbook.save(output)
    return output.getvalue()


def export_fuel_entries_pdf(
    rows: list[dict[str, Any]],
    institution: Any,
    filters: dict[str, Any],
) -> bytes:
    pdf = _PdfBuilder(width=842, height=595)
    pdf.new_page()
    subtitle = _fuel_filter_text(filters, rows)
    columns = (
        ("S.No", "sno", 22),
        ("Voucher No", "voucher_no", 56),
        ("Date", "voucher_date", 44),
        ("Vehicle No", "vehicle_number", 54),
        ("Payment To", "party_name", 74),
        ("Qty (L)", "fuel_quantity", 38),
        ("Amount", "total_debit", 54),
        ("Reading", "fuel_reading", 44),
        ("Mode", "payment_mode", 54),
        ("Account", "head_name", 82),
        ("Status", "status", 52),
    )
    per_page = 19
    chunks = [rows[i : i + per_page] for i in range(0, len(rows), per_page)] or [[]]
    for page_index, chunk in enumerate(chunks):
        if page_index:
            pdf.new_page()
        _header(
            pdf,
            institution,
            "FUEL ENTRY REGISTER",
            f"{subtitle}   |   {len(rows)} record(s)",
        )
        top = pdf.height - 58
        x = 18
        for heading, _, width in columns:
            pdf.text(heading, x, top, 7, bold=True)
            x += width
        pdf.line(18, top - 4, 824, top - 4)
        y = top - 18
        for offset, row in enumerate(chunk, start=page_index * per_page + 1):
            x = 18
            for _, key, width in columns:
                value = offset if key == "sno" else row.get(key)
                if key in {"total_debit", "fuel_quantity", "fuel_reading"}:
                    value = _money(value)
                elif key in {"status", "payment_mode"}:
                    value = _pdf_text(value).replace("_", " ").title()
                else:
                    value = _pdf_text(value)
                pdf.text(value[: max(6, int(width / 4.1))], x, y, 6.8)
                x += width
            pdf.line(18, y - 4, 824, y - 4)
            y -= 18
        pdf.text(
            f"Filtered amount: {_money(sum(float(row.get('total_debit') or 0) for row in rows))}",
            18,
            34,
            9,
            bold=True,
        )
        pdf.text(
            f"Filtered quantity: {sum(float(row.get('fuel_quantity') or 0) for row in rows):.2f} L",
            18,
            22,
            8,
        )
        pdf.right_text(f"Page {page_index + 1} of {len(chunks)}", 824, 34, 8)
    return pdf.build()
