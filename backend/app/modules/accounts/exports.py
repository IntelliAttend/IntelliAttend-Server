"""Voucher exports generated from the same rows the Manage Vouchers grid uses.

Excel uses openpyxl (already a project dependency). PDFs are written with a
small dependency-free A4 PDF builder so no extra runtime package is required.
No export writes to the database — it only serialises the filtered result.
"""

from __future__ import annotations

import io
import pathlib
import re
from datetime import UTC, date, datetime
from typing import Any, Iterable

from openpyxl import Workbook
from openpyxl.drawing.image import Image as ExcelImage
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from app.core.time import now as tenant_now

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
    ("payee_type_name", "Payee Type", 18),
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


_LOGO_CACHE: dict[str, bytes] | None = None


def _logo_png_bytes() -> bytes | None:
    """White IntelliAttend mark (PNG) for the letterhead band and watermark."""
    global _LOGO_CACHE
    if _LOGO_CACHE is not None and "png" in _LOGO_CACHE:
        return _LOGO_CACHE.get("png")
    _LOGO_CACHE = {}
    try:
        import io as _io

        from PIL import Image

        candidates = [
            pathlib.Path(__file__).resolve().parents[3] / "IntelliAttend-AdminPanel" / "src" / "assets" / "logo_square.png",
            pathlib.Path("/Users/bijjalasrisai/Dev/IntelliAttend-AdminPanel/src/assets/logo_square.png"),
            pathlib.Path.cwd() / "src" / "assets" / "logo_square.png",
            pathlib.Path(__file__).resolve().parents[2] / "assets" / "logo_square.png",
        ]
        src = next((c for c in candidates if c.is_file()), None)
        if src is None:
            return None
        img = Image.open(src).convert("RGBA")
        white = Image.new("RGBA", img.size, (255, 255, 255, 0))
        white.putalpha(img.split()[3])
        buf = _io.BytesIO()
        white.save(buf, format="PNG")
        _LOGO_CACHE["png"] = buf.getvalue()
        return _LOGO_CACHE["png"]
    except Exception:
        return None


def _asset_bytes(filename: str, *, watermark_opacity: float | None = None) -> bytes | None:
    """Load a PNG from the AdminPanel assets directory (optional alpha scaling)."""
    try:
        from PIL import Image

        candidates = [
            pathlib.Path(__file__).resolve().parents[3]
            / "IntelliAttend-AdminPanel" / "src" / "assets" / filename,
            pathlib.Path("/Users/bijjalasrisai/Dev/IntelliAttend-AdminPanel/src/assets") / filename,
            pathlib.Path.cwd() / "src" / "assets" / filename,
        ]
        src = next((c for c in candidates if c.is_file()), None)
        if src is None:
            return None
        img = Image.open(src).convert("RGBA")
        if watermark_opacity is not None:
            alpha = img.split()[3].point(lambda a: int(a * watermark_opacity))
            img.putalpha(alpha)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()
    except Exception:
        return None


def _clean_remark(value: Any) -> str:
    """Drop HTML/script test junk and cap Remarks so Excel rows stay readable."""
    text = str(value or "")
    if re.search(r"<\s*script|<[^>]+>", text, re.I):
        return ""
    text = re.sub(r"\s+", " ", text).strip()
    return text[:120] + ("\u2026" if len(text) > 120 else "")


def _jpeg_xobject_stream() -> tuple[bytes, int, int] | None:
    """Decode the white logo once into raw RGB rows for an inline image XObject."""
    global _LOGO_CACHE
    if _LOGO_CACHE and "rgb" in _LOGO_CACHE:
        return _LOGO_CACHE["rgb_bytes"], _LOGO_CACHE["w"], _LOGO_CACHE["h"]  # type: ignore[return-value]
    png = _logo_png_bytes()
    if not png:
        return None
    try:
        import io as _io

        from PIL import Image

        img = Image.open(_io.BytesIO(png)).convert("RGBA")
        # Downscale for watermark/header use; keep aspect.
        img.thumbnail((160, 160))
        rgb = Image.new("RGB", img.size, (255, 255, 255))
        rgb.paste(img, mask=img.split()[3])
        buf = _io.BytesIO()
        rgb.save(buf, format="JPEG", quality=88)
        data = buf.getvalue()
        if _LOGO_CACHE is None:
            _LOGO_CACHE = {}
        _LOGO_CACHE["rgb"] = b"1"
        _LOGO_CACHE["rgb_bytes"] = data
        _LOGO_CACHE["w"] = rgb.width
        _LOGO_CACHE["h"] = rgb.height
        return data, rgb.width, rgb.height
    except Exception:
        return None


def _color_logo_stream() -> tuple[bytes, int, int] | None:
    """Original coloured logo as JPEG rows (for the faint watermark)."""
    global _LOGO_CACHE
    if _LOGO_CACHE and "color_bytes" in _LOGO_CACHE:
        return _LOGO_CACHE["color_bytes"], _LOGO_CACHE["color_w"], _LOGO_CACHE["color_h"]  # type: ignore[return-value]
    try:
        import io as _io

        from PIL import Image

        candidates = [
            pathlib.Path(__file__).resolve().parents[3] / "IntelliAttend-AdminPanel" / "src" / "assets" / "logo_square.png",
            pathlib.Path("/Users/bijjalasrisai/Dev/IntelliAttend-AdminPanel/src/assets/logo_square.png"),
            pathlib.Path.cwd() / "src" / "assets" / "logo_square.png",
        ]
        src = next((c for c in candidates if c.is_file()), None)
        if src is None:
            return None
        img = Image.open(src).convert("RGBA")
        img.thumbnail((220, 220))
        rgb = Image.new("RGB", img.size, (255, 255, 255))
        rgb.paste(img, mask=img.split()[3])
        buf = _io.BytesIO()
        rgb.save(buf, format="JPEG", quality=88)
        data = buf.getvalue()
        if _LOGO_CACHE is None:
            _LOGO_CACHE = {}
        _LOGO_CACHE["color_bytes"] = data
        _LOGO_CACHE["color_w"] = rgb.width
        _LOGO_CACHE["color_h"] = rgb.height
        return data, rgb.width, rgb.height
    except Exception:
        return None


def _institution_logo_stream(institution: Any) -> tuple[bytes, int, int] | None:
    """The institution's own logo (from its profile) as JPEG rows, or None.

    ``logo_url`` may be an http(s) URL, a local file path, or a bundled
    asset filename (e.g. ``college_logo.png`` resolved from the AdminPanel
    assets folder). Cached per URL.
    """
    url = getattr(institution, "logo_url", None)
    if not url:
        return None
    global _LOGO_CACHE
    cache_key = f"inst:{url}"
    if _LOGO_CACHE and cache_key in _LOGO_CACHE:
        return _LOGO_CACHE[f"{cache_key}_bytes"], _LOGO_CACHE[f"{cache_key}_w"], _LOGO_CACHE[f"{cache_key}_h"]  # type: ignore[return-value]
    try:
        import io as _io
        import urllib.request

        from PIL import Image

        raw: bytes | None = None
        if str(url).startswith(("http://", "https://")):
            request = urllib.request.Request(str(url), headers={"User-Agent": "IntelliAttend"})
            with urllib.request.urlopen(request, timeout=5) as response:
                raw = response.read()
        else:
            candidates = [
                pathlib.Path(str(url)),
                pathlib.Path(__file__).resolve().parents[3] / "IntelliAttend-AdminPanel" / "src" / "assets" / pathlib.Path(str(url)).name,
                pathlib.Path("/Users/bijjalasrisai/Dev/IntelliAttend-AdminPanel/src/assets") / pathlib.Path(str(url)).name,
                pathlib.Path.cwd() / "src" / "assets" / pathlib.Path(str(url)).name,
                pathlib.Path(__file__).resolve().parents[2] / "assets" / pathlib.Path(str(url)).name,
            ]
            src = next((c for c in candidates if c.is_file()), None)
            if src is not None:
                raw = src.read_bytes()
        if not raw:
            return None
        img = Image.open(_io.BytesIO(raw)).convert("RGBA")
        img.thumbnail((260, 260))
        rgb = Image.new("RGB", img.size, (255, 255, 255))
        rgb.paste(img, mask=img.split()[3])
        buf = _io.BytesIO()
        rgb.save(buf, format="JPEG", quality=88)
        data = buf.getvalue()
        if _LOGO_CACHE is None:
            _LOGO_CACHE = {}
        _LOGO_CACHE[f"{cache_key}_bytes"] = data
        _LOGO_CACHE[f"{cache_key}_w"] = rgb.width
        _LOGO_CACHE[f"{cache_key}_h"] = rgb.height
        return data, rgb.width, rgb.height
    except Exception:
        return None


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


def _institution_lines(institution: Any) -> list[str]:
    """Standard letterhead lines: name, address, contact (same as frontend template)."""
    if institution is None:
        return ["IntelliAttend"]
    name = _institution_name(institution)
    address_parts = [
        getattr(institution, "address_line1", None),
        getattr(institution, "address_line2", None),
        getattr(institution, "city", None),
        getattr(institution, "state", None),
        getattr(institution, "postal_code", None),
    ]
    address = ", ".join(str(part) for part in address_parts if part)
    contact_parts = [getattr(institution, "contact_phone", None), getattr(institution, "contact_email", None)]
    contact = "  |  ".join(str(part) for part in contact_parts if part)
    return [line for line in (name, address, contact) if line]



# ── Branded Excel layout (shared by every Excel export) ─────────────────────
# Mirrors the Ledger Report reference: institution letterhead left, report
# title / period / generated right, navy rule, light-blue summary boxes,
# light-blue table header, navy footer rule + "Powered by IntelliAttend".
BRAND_NAVY = "163054"
BRAND_TEAL = "0F766E"
BRAND_LIME = "84CC16"
BRAND_GREY = "64748B"
BRAND_BOX_FILL = "DCE9F7"
BRAND_BOX_BORDER = "7FA8D9"
BRAND_HEAD_FILL = "D9E8F5"
BRAND_HEAD_BORDER = "A9C3DE"
BRAND_ROW_BORDER = "D9E1EA"


def _excel_spans(ncols: int, nparts: int) -> list[tuple[int, int]]:
    if nparts <= 0:
        return []
    spans: list[tuple[int, int]] = []
    start = 1
    for index in range(nparts):
        remaining = nparts - index
        width = -(-(ncols - start + 1) // remaining)  # ceil
        end = ncols if index == nparts - 1 else start + width - 1
        spans.append((start, end))
        start = end + 1
    return spans


def apply_branded_excel_header(
    sheet: Any,
    *,
    title: str,
    ncols: int,
    institution: Any = None,
    institution_name: str | None = None,
    scope: str = "",
    period: str = "",
    generated_by: str | None = None,
    summary_boxes: Iterable[tuple[str, Any]] = (),
    columns: list[str] | None = None,
    widths: list[int] | None = None,
) -> int:
    """Write the shared branded header; return the first data row.

    Row layout: 1 institution/title, 2 scope/period, 3 generated (right),
    4 navy rule, 5 spacer, 6-7 summary boxes (optional), 8 spacer,
    then the table header row (when ``columns`` is given).
    """
    sheet.sheet_view.showGridLines = False
    ncols = max(1, ncols)
    if widths:
        for index, width in enumerate(widths, start=1):
            sheet.column_dimensions[get_column_letter(index)].width = width

    box_fill = PatternFill("solid", fgColor=BRAND_BOX_FILL)
    box_side = Side(style="thin", color=BRAND_BOX_BORDER)
    box_border = Border(left=box_side, right=box_side, top=box_side, bottom=box_side)
    head_fill = PatternFill("solid", fgColor=BRAND_HEAD_FILL)
    head_side = Side(style="thin", color=BRAND_HEAD_BORDER)
    head_border = Border(left=head_side, right=head_side, top=head_side, bottom=head_side)

    def style_range(row, col_from, col_to, *, fill=None, border=None, font=None, align=None):
        for col in range(col_from, col_to + 1):
            cell = sheet.cell(row=row, column=col)
            if fill is not None:
                cell.fill = fill
            if border is not None:
                cell.border = border
            if font is not None:
                cell.font = font
            if align is not None:
                cell.alignment = align

    def merged(row, col_from, col_to, value=None, *, fill=None, border=None, font=None, align=None, height=None):
        if col_to > col_from:
            sheet.merge_cells(start_row=row, start_column=col_from, end_row=row, end_column=col_to)
        if value is not None:
            sheet.cell(row=row, column=col_from, value=value)
        style_range(row, col_from, col_to, fill=fill, border=border, font=font, align=align)
        if height is not None:
            sheet.row_dimensions[row].height = height

    try:
        logo = _excel_letterhead_image(institution)
        if logo is not None:
            sheet.add_image(logo, "A1")
    except Exception:
        pass

    inst_name = institution_name or _institution_name(institution)
    left_start = 3 if ncols >= 8 else 1
    split = max(left_start, ncols // 2)
    if split >= ncols:
        split = ncols - 1
    left_end, right_start = split, split + 1

    merged(1, left_start, left_end, str(inst_name).upper(),
           font=Font(bold=True, size=16, color=BRAND_NAVY),
           align=Alignment(horizontal="left", vertical="center"), height=30)
    merged(1, right_start, ncols, str(title).upper(),
           font=Font(bold=True, size=16, color=BRAND_NAVY),
           align=Alignment(horizontal="right", vertical="center"))
    if scope:
        merged(2, left_start, left_end, scope, font=Font(size=9, color=BRAND_GREY),
               align=Alignment(horizontal="left", vertical="center", wrap_text=True), height=16)
    if period:
        merged(2, right_start, ncols, period, font=Font(size=9, color=BRAND_GREY),
               align=Alignment(horizontal="right", vertical="center"), height=16)
    generated = tenant_now().strftime('%d/%m/%Y, %I:%M:%S %p')
    generated_text = f"Generated: {generated}" + (f" by {generated_by}" if generated_by else "")
    merged(3, right_start, ncols, generated_text, font=Font(size=8, color=BRAND_GREY),
           align=Alignment(horizontal="right", vertical="center"), height=16)
    sheet.row_dimensions[4].height = 4
    style_range(4, 1, ncols, fill=PatternFill("solid", fgColor=BRAND_NAVY))
    sheet.row_dimensions[5].height = 6

    boxes = [(str(label), str(value)) for label, value in summary_boxes]
    next_row = 6
    if boxes:
        for (col_from, col_to), (label, value) in zip(_excel_spans(ncols, len(boxes)), boxes):
            merged(6, col_from, col_to, label.upper(), fill=box_fill, border=box_border,
                   font=Font(bold=True, size=8, color=BRAND_NAVY),
                   align=Alignment(horizontal="left", vertical="center", indent=1, wrap_text=True), height=18)
            merged(7, col_from, col_to, value, fill=box_fill, border=box_border,
                   font=Font(bold=True, size=12, color=BRAND_NAVY),
                   align=Alignment(horizontal="left", vertical="center", indent=1, wrap_text=True), height=24)
        sheet.row_dimensions[8].height = 6
        next_row = 9

    if columns:
        header_row = next_row
        for index, label in enumerate(columns, start=1):
            cell = sheet.cell(row=header_row, column=index, value=label)
            cell.font = Font(bold=True, size=9, color=BRAND_NAVY)
            cell.fill = head_fill
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            cell.border = head_border
        sheet.row_dimensions[header_row].height = 28
        next_row = header_row + 1

    sheet.freeze_panes = sheet.cell(row=next_row, column=1)
    return next_row


def _excel_total_row(sheet: Any, row: int, ncols: int) -> None:
    side = Side(style="thin", color=BRAND_HEAD_BORDER)
    border = Border(left=side, right=side, top=side, bottom=side)
    for col in range(1, ncols + 1):
        cell = sheet.cell(row=row, column=col)
        cell.font = Font(bold=True, size=9, color=BRAND_NAVY)
        cell.fill = PatternFill("solid", fgColor=BRAND_BOX_FILL)
        cell.border = border


def _excel_footer(sheet: Any, last_row: int, ncols: int, left_text: str = "", right_text: str = "") -> int:
    """Navy footer rule, totals summary line and lime/teal brand line."""
    side = Side(style="thin", color=BRAND_HEAD_BORDER)
    rule_row = last_row + 1
    sheet.row_dimensions[rule_row].height = 3
    for col in range(1, ncols + 1):
        sheet.cell(row=rule_row, column=col).fill = PatternFill("solid", fgColor=BRAND_NAVY)
    footer_row = rule_row + 1
    split = max(1, ncols // 2)
    if left_text:
        if split > 1:
            sheet.merge_cells(start_row=footer_row, start_column=1, end_row=footer_row, end_column=split)
        cell = sheet.cell(row=footer_row, column=1, value=left_text)
        cell.font = Font(bold=True, size=10, color=BRAND_NAVY)
        cell.alignment = Alignment(horizontal="left", vertical="center")
    if right_text:
        if split < ncols:
            sheet.merge_cells(start_row=footer_row, start_column=split + 1, end_row=footer_row, end_column=ncols)
        cell = sheet.cell(row=footer_row, column=split + 1, value=right_text)
        cell.font = Font(bold=True, size=10, color=BRAND_NAVY)
        cell.alignment = Alignment(horizontal="right", vertical="center")
    sheet.row_dimensions[footer_row].height = 20
    brand_row = footer_row + 2
    sheet.row_dimensions[brand_row].height = 2
    for col in range(1, ncols + 1):
        sheet.cell(row=brand_row, column=col).border = Border(bottom=Side(style="thick", color=BRAND_LIME))
    if ncols > 1:
        sheet.merge_cells(start_row=brand_row + 1, start_column=1, end_row=brand_row + 1, end_column=ncols)
    cell = sheet.cell(row=brand_row + 1, column=1, value="Powered by IntelliAttend")
    cell.font = Font(bold=True, italic=True, size=11, color=BRAND_TEAL)
    cell.alignment = Alignment(horizontal="right", vertical="center")
    sheet.row_dimensions[brand_row + 1].height = 18
    _ = side
    return brand_row + 2


def _excel_page_setup(sheet: Any) -> None:
    from openpyxl.worksheet.properties import PageSetupProperties

    sheet.page_setup.orientation = "landscape"
    sheet.page_setup.paperSize = sheet.PAPERSIZE_A4
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    sheet.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
    sheet.page_margins.left = sheet.page_margins.right = 0.3
    sheet.page_margins.top = 0.4
    sheet.page_margins.bottom = 0.45
    sheet.page_margins.header = sheet.page_margins.footer = 0.2
    sheet.oddFooter.left.text = "IntelliAttend"
    sheet.oddFooter.right.text = "Page &P of &N"


def style_branded_sheet_from_meta(sheet: Any, title: str, meta: list[str], columns: list[str], widths: list[int]) -> int:
    """Legacy ``_style_sheet`` adapter (stores / student-expenses).

    Returns the table header row, matching the old helper's contract.
    """
    if " \u2014 " in title:
        institution_name, report_title = title.split(" \u2014 ", 1)
    else:
        institution_name, report_title = "IntelliAttend", title
    generated_line = next((m for m in meta if str(m).startswith("Generated")), None)
    other = [str(m) for m in meta if m != generated_line]
    scope = other[0] if other else ""
    period = other[1] if len(other) > 1 else ""
    boxes: list[tuple[str, str]] = []
    for line in other:
        if ":" in line:
            key, value = line.split(":", 1)
            boxes.append((key.strip().upper(), value.strip()))
    first_data_row = apply_branded_excel_header(
        sheet,
        title=report_title,
        ncols=max(1, len(columns)),
        institution_name=institution_name,
        scope=scope,
        period=period,
        summary_boxes=boxes[:4],
        columns=list(columns),
        widths=list(widths),
    )
    return first_data_row - 1



def _row_amount(row: dict[str, Any]) -> float:
    return float(row.get("total_debit") or 0)


def _is_cancelled(row: dict[str, Any]) -> bool:
    return str(row.get("status") or "").upper() == "CANCELLED"


def _voucher_type(row: dict[str, Any]) -> str:
    return str(row.get("voucher_type") or "").upper()


def _payment_mode(row: dict[str, Any]) -> str:
    return str(row.get("payment_mode") or "UNSPECIFIED").upper()


def _section_header(sheet: Any, row: int, title: str, ncols: int) -> int:
    sheet.merge_cells(start_row=row, start_column=1, end_row=row, end_column=ncols)
    cell = sheet.cell(row=row, column=1, value=title)
    cell.font = Font(bold=True, size=11, color=NAVY)
    cell.fill = PatternFill("solid", fgColor="DCE9F7")
    cell.alignment = Alignment(vertical="center", indent=1)
    sheet.row_dimensions[row].height = 22
    return row + 1


def _table_header(sheet: Any, row: int, headings: list[str]) -> int:
    for col, heading in enumerate(headings, start=1):
        cell = sheet.cell(row=row, column=col, value=heading)
        cell.font = Font(bold=True, size=9, color=NAVY)
        cell.fill = PatternFill("solid", fgColor=LIGHT)
        cell.border = Border(bottom=Side(style="thin", color=BORDER))
        cell.alignment = Alignment(vertical="center", horizontal="center", wrap_text=True)
    sheet.row_dimensions[row].height = 26
    return row + 1


def _write_summary_table(
    sheet: Any,
    start_row: int,
    headings: list[str],
    data_rows: list[list[Any]],
    money_cols: set[int],
    total_label: str | None = None,
) -> int:
    row = _table_header(sheet, start_row, headings)
    first_data = row
    for values in data_rows:
        for col, value in enumerate(values, start=1):
            cell = sheet.cell(row=row, column=col, value=value)
            cell.font = Font(size=9)
            cell.border = Border(bottom=Side(style="hair", color=BORDER))
            if col in money_cols:
                cell.number_format = '#,##0.00'
                cell.alignment = Alignment(horizontal="right", vertical="center")
            else:
                cell.alignment = Alignment(vertical="center", wrap_text=True)
        sheet.row_dimensions[row].height = 18
        row += 1
    if total_label is not None:
        for col in range(1, len(headings) + 1):
            cell = sheet.cell(row=row, column=col)
            cell.font = Font(bold=True, size=9, color=NAVY)
            cell.fill = PatternFill("solid", fgColor="DCE9F7")
            cell.border = Border(top=Side(style="thin", color=NAVY))
            if col in money_cols:
                cell.number_format = '#,##0.00'
                cell.alignment = Alignment(horizontal="right", vertical="center")
        sheet.cell(row=row, column=1, value=total_label)
        for col in money_cols:
            sheet.cell(row=row, column=col, value=sum(
                float(sheet.cell(row=r, column=col).value or 0)
                for r in range(first_data, row)
            ))
        sheet.row_dimensions[row].height = 20
        row += 1
    return row + 2


def _operations_summary_sheet(workbook: Workbook, rows: list[dict[str, Any]]) -> None:
    """Add a second sheet itemising every operation, mode and staff payout."""
    sheet = workbook.create_sheet("Operations Summary")
    active = [row for row in rows if not _is_cancelled(row)]
    cancelled = [row for row in rows if _is_cancelled(row)]
    ncols = 7

    sheet.merge_cells(start_row=1, start_column=1, end_row=1, end_column=ncols)
    title = sheet.cell(row=1, column=1, value="VOUCHER OPERATIONS SUMMARY")
    title.font = Font(bold=True, size=14, color=NAVY)
    sheet.row_dimensions[1].height = 28
    sheet.merge_cells(start_row=2, start_column=1, end_row=2, end_column=ncols)
    note = sheet.cell(
        row=2, column=1,
        value="Cancelled vouchers are excluded from all totals and shown separately for audit.",
    )
    note.font = Font(italic=True, size=9, color="64748B")
    sheet.row_dimensions[2].height = 18

    # 1. By payment mode: cash / UPI / NEFT received vs paid
    row = _section_header(sheet, 4, "1. BY PAYMENT MODE (CASH, UPI, ETC.)", ncols)
    modes = sorted({_payment_mode(r) for r in rows} or {"CASH"})
    mode_rows: list[list[Any]] = []
    for mode in modes:
        m_active = [r for r in active if _payment_mode(r) == mode]
        m_cancelled = [r for r in cancelled if _payment_mode(r) == mode]
        received = sum(_row_amount(r) for r in m_active if _voucher_type(r) == "RECEIPT")
        paid = sum(_row_amount(r) for r in m_active if _voucher_type(r) == "PAYMENT")
        other = sum(_row_amount(r) for r in m_active if _voucher_type(r) not in {"RECEIPT", "PAYMENT"})
        mode_rows.append([
            mode.title(), received, paid, other,
            received + paid + other,
            sum(_row_amount(r) for r in m_cancelled),
            len(m_active),
        ])
    row = _write_summary_table(
        sheet, row,
        ["Payment Mode", "Amount Received (In)", "Amount Paid / Spent (Out)",
         "Other Active", "Net Total (Active)", "Cancelled (Excluded)", "Active Vouchers"],
        mode_rows, money_cols={2, 3, 4, 5, 6}, total_label="TOTAL",
    )

    # 2. Amount given to workers / employees (active payment vouchers)
    row = _section_header(sheet, row, "2. AMOUNT GIVEN TO WORKERS / EMPLOYEES (ACTIVE PAYMENTS)", ncols)
    payout_groups: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    for r in active:
        if _voucher_type(r) != "PAYMENT":
            continue
        key = (
            str(r.get("payee_type_name") or r.get("party_name") or "Unspecified"),
            str(r.get("debit_account_name") or "—"),
            _payment_mode(r).title(),
        )
        payout_groups.setdefault(key, []).append(r)
    payout_rows = [
        [payee, head, mode, len(group), sum(_row_amount(r) for r in group), '', '']
        for (payee, head, mode), group in sorted(payout_groups.items())
    ]
    row = _write_summary_table(
        sheet, row,
        ["Payee Type / Employee", "Head / Account", "Mode", "Vouchers",
         "Amount Given (Rs.)", "", ""],
        payout_rows, money_cols={5},
        total_label="TOTAL GIVEN TO WORKERS / EMPLOYEES" if payout_rows else None,
    )

    # 3. Final position
    row = _section_header(sheet, row, "3. FINAL POSITION", ncols)
    received_total = sum(_row_amount(r) for r in active if _voucher_type(r) == "RECEIPT")
    paid_total = sum(_row_amount(r) for r in active if _voucher_type(r) == "PAYMENT")
    other_total = sum(_row_amount(r) for r in active if _voucher_type(r) not in {"RECEIPT", "PAYMENT"})
    net_total = sum(_row_amount(r) for r in active)
    cancelled_total = sum(_row_amount(r) for r in cancelled)
    final_rows = [
        ["Total Amount Received (In)", received_total, "", "", "", "", ""],
        ["Total Amount Paid / Spent (Out)", paid_total, "", "", "", "", ""],
        ["Other Active Vouchers (Journal / Contra)", other_total, "", "", "", "", ""],
        ["NET TOTAL (EXCLUDING CANCELLED)", net_total, "", "", "", "", ""],
        ["Cancelled Vouchers (Excluded)", cancelled_total, "", "", "", "", ""],
        ["Gross Amount (All Rows)", net_total + cancelled_total, "", "", "", "", ""],
    ]
    _write_summary_table(sheet, row, ["Description", "Amount (Rs.)", "", "", "", "", ""], final_rows, money_cols={2})

    for idx, width in enumerate([34, 22, 24, 18, 22, 22, 18], start=1):
        sheet.column_dimensions[get_column_letter(idx)].width = width
    _excel_page_setup(sheet)


SCHOOL_NAME = "SRI SHANTINIKETAN CBSE SCHOOL"
SCHOOL_AFFILIATION = "Affiliation No. 130730 \u2022 CBSE"
SCHOOL_ADDRESS = "Kanthi Nagar, Nandyal"


def _excel_watermark(sheet: Any, anchor: str, size: tuple[int, int] = (420, 356)) -> None:
    """Stamp a faint IntelliAttend logo watermark in the centre of the sheet."""
    data = _asset_bytes("intelliattend_logo.png", watermark_opacity=0.10)
    if not data:
        return
    try:
        img = ExcelImage(io.BytesIO(data))
        img.width, img.height = size
        sheet.add_image(img, anchor)
    except Exception:
        pass


def _voucher_centered_header(
    sheet: Any,
    ncols: int,
    filters: dict[str, Any],
    summary_boxes: tuple[tuple[str, Any], ...],
    widths: list[int],
) -> int:
    """School letterhead: school logo left, all text centered, no right logo."""
    # Thin teal authority bar at the very top (like the PDF letterhead), no lines between text.
    for col in range(1, ncols + 1):
        sheet.cell(row=1, column=col).fill = PatternFill("solid", fgColor="0D9488")
    sheet.row_dimensions[1].height = 8

    school_logo = _asset_bytes("sri_shantiniketan_logo.png")
    if school_logo:
        try:
            img = ExcelImage(io.BytesIO(school_logo))
            img.width, img.height = 96, 96
            sheet.add_image(img, "A2")
        except Exception:
            pass

    def centered_row(
        row_num: int,
        value: str,
        *,
        size: float,
        bold: bool = False,
        color: str = "64748B",
        height: float = 18,
    ) -> None:
        sheet.merge_cells(start_row=row_num, start_column=1, end_row=row_num, end_column=ncols)
        cell = sheet.cell(row=row_num, column=1, value=value)
        cell.font = Font(bold=bold, size=size, color=color)
        cell.alignment = Alignment(horizontal="center", vertical="center")
        sheet.row_dimensions[row_num].height = height

    extra_filters = [
        f"{key.replace('_', ' ').title()}: {value}"
        for key, value in filters.items()
        if value not in (None, "", 0)
        and key not in {"page", "page_size", "sort_by", "sort_dir", "date_from", "date_to"}
    ]
    period = f"{filters.get('date_from') or 'Beginning'} to {filters.get('date_to') or 'Today'}"
    filter_label = " \u2014 ".join([period, "   |   ".join(extra_filters) if extra_filters else "All Vouchers"])

    centered_row(2, SCHOOL_NAME, size=16, bold=True, color=NAVY, height=74)
    centered_row(3, SCHOOL_AFFILIATION, size=9, color="475569", height=18)
    centered_row(4, SCHOOL_ADDRESS, size=9, color="94A3B8", height=18)
    sheet.row_dimensions[5].height = 14
    centered_row(6, "ACCOUNTS SECTION", size=12, bold=True, color=NAVY, height=24)
    centered_row(7, filter_label, size=9, color="64748B", height=18)

    # No divider lines between text rows — clean letterhead.
    sheet.row_dimensions[8].height = 6

    spans = [(1, 4), (5, 8), (9, 11), (12, ncols)]
    for (label, value), (from_col, to_col) in zip(summary_boxes, spans):
        sheet.merge_cells(start_row=9, start_column=from_col, end_row=9, end_column=to_col)
        sheet.merge_cells(start_row=10, start_column=from_col, end_row=10, end_column=to_col)
        lcell = sheet.cell(row=9, column=from_col, value=str(label))
        vcell = sheet.cell(row=10, column=from_col, value=str(value))
        lcell.font = Font(bold=True, size=8, color=NAVY)
        vcell.font = Font(bold=True, size=12, color=NAVY)
        lcell.alignment = Alignment(horizontal="left", vertical="center", indent=1)
        vcell.alignment = Alignment(horizontal="left", vertical="center", indent=1)
        for row_num in (9, 10):
            for col in range(from_col, to_col + 1):
                c = sheet.cell(row=row_num, column=col)
                c.fill = PatternFill("solid", fgColor="DCE9F7")
    sheet.row_dimensions[9].height = 18
    sheet.row_dimensions[10].height = 24
    sheet.row_dimensions[11].height = 6

    header_row = 12
    for col, (_, heading, _) in enumerate(REGISTER_COLUMNS, start=1):
        cell = sheet.cell(row=header_row, column=col, value=heading)
        cell.font = Font(bold=True, size=9, color=NAVY)
        cell.fill = PatternFill("solid", fgColor="D9E8F5")
        cell.alignment = Alignment(vertical="center", horizontal="center", wrap_text=True)
    sheet.row_dimensions[header_row].height = 28
    for col, width in enumerate(widths, start=1):
        sheet.column_dimensions[get_column_letter(col)].width = width
    return header_row + 1


def _voucher_bottom_details(
    sheet: Any,
    start_row: int,
    ncols: int,
    rows: list[dict[str, Any]],
    active_rows: list[dict[str, Any]],
    cancelled_rows: list[dict[str, Any]],
) -> int:
    """Bottom one-by-one summary, payouts ('paid to'), and receipts ('received from')."""
    from app.services.fee_service import cashbox_pool

    cash_paid = sum(_row_amount(r) for r in active_rows if cashbox_pool(_payment_mode(r)) == "cash")
    upi_bank_paid = sum(_row_amount(r) for r in active_rows if cashbox_pool(_payment_mode(r)) == "upi_bank")
    received_total = sum(_row_amount(r) for r in active_rows if _voucher_type(r) == "RECEIPT")
    paid_total = sum(_row_amount(r) for r in active_rows if _voucher_type(r) == "PAYMENT")
    cancelled_amount = sum(_row_amount(r) for r in cancelled_rows)
    net_total = sum(_row_amount(r) for r in active_rows)

    row = start_row + 2
    row = _section_header(sheet, row, "BOTTOM SUMMARY (ONE BY ONE)", ncols)
    lines = [
        ("Total Amount in Cash (Paid via Cash Vouchers)", cash_paid, False),
        ("Total Amount in UPI / Bank (Paid via UPI / Bank Vouchers)", upi_bank_paid, False),
        ("Total Amount Received (In)", received_total, False),
        ("Total Amount Spent (Out)", paid_total, False),
        ("Cancelled Vouchers (Excluded)", cancelled_amount, False),
        ("NET TOTAL (EXCLUDING CANCELLED)", net_total, True),
    ]
    for label, amount, bold in lines:
        sheet.merge_cells(start_row=row, start_column=1, end_row=row, end_column=6)
        lcell = sheet.cell(row=row, column=1, value=label)
        acell = sheet.cell(row=row, column=7, value=round(amount, 2))
        acell.number_format = '#,##0.00'
        acell.alignment = Alignment(horizontal="right", vertical="center")
        for col in range(1, ncols + 1):
            c = sheet.cell(row=row, column=col)
            c.border = Border(bottom=Side(style="hair", color=BORDER))
            if bold:
                c.fill = PatternFill("solid", fgColor="DCE9F7")
                c.font = Font(bold=True, size=9, color=NAVY)
            else:
                c.font = Font(size=9, color="334155")
        lcell.alignment = Alignment(horizontal="left", vertical="center", indent=1)
        sheet.row_dimensions[row].height = 20
        row += 1

    # Paid to: workers / employees / parties, one line per active payment voucher
    row += 1
    row = _section_header(sheet, row, "PAID TO \u2014 WORKERS / EMPLOYEES / PARTIES (ONE BY ONE)", ncols)
    payout_spans = [(1, 3), (4, 5), (6, 7), (8, 10), (11, 12), (13, ncols)]
    payout_heads = ["Recipient", "Payee Type", "Payment Mode", "Voucher No", "Date", "Amount (Rs.)"]
    for heading, (from_col, to_col) in zip(payout_heads, payout_spans):
        sheet.merge_cells(start_row=row, start_column=from_col, end_row=row, end_column=to_col)
        c = sheet.cell(row=row, column=from_col, value=heading)
        c.font = Font(bold=True, size=9, color=NAVY)
        c.fill = PatternFill("solid", fgColor=LIGHT)
        c.alignment = Alignment(horizontal="center", vertical="center")
    sheet.row_dimensions[row].height = 22
    row += 1
    payments = [r for r in active_rows if _voucher_type(r) == "PAYMENT"]
    for r in payments:
        vals = [
            str(r.get("party_name") or "—"),
            str(r.get("payee_type_name") or "—"),
            _payment_mode(r).title(),
            str(r.get("voucher_no") or "—"),
            str(r.get("voucher_date") or "")[:10],
            round(_row_amount(r), 2),
        ]
        for value, (from_col, to_col) in zip(vals, payout_spans):
            sheet.merge_cells(start_row=row, start_column=from_col, end_row=row, end_column=to_col)
            c = sheet.cell(row=row, column=from_col, value=value)
            c.font = Font(size=9)
            c.border = Border(bottom=Side(style="hair", color=BORDER))
            if from_col == 13:
                c.number_format = '#,##0.00'
                c.alignment = Alignment(horizontal="right", vertical="center")
            else:
                c.alignment = Alignment(horizontal="left", vertical="center")
        sheet.row_dimensions[row].height = 18
        row += 1
    if not payments:
        sheet.cell(row=row, column=1, value="No active payment vouchers in this filter.").font = Font(italic=True, size=9, color="64748B")
        row += 1

    # Received from: students / parties, one line per active receipt voucher
    row += 1
    row = _section_header(sheet, row, "RECEIVED FROM \u2014 STUDENTS / PARTIES (ONE BY ONE)", ncols)
    recv_spans = [(1, 4), (5, 7), (8, 10), (11, 12), (13, ncols)]
    recv_heads = ["Payer / Received From", "Payment Mode", "Voucher No", "Date", "Amount (Rs.)"]
    for heading, (from_col, to_col) in zip(recv_heads, recv_spans):
        sheet.merge_cells(start_row=row, start_column=from_col, end_row=row, end_column=to_col)
        c = sheet.cell(row=row, column=from_col, value=heading)
        c.font = Font(bold=True, size=9, color=NAVY)
        c.fill = PatternFill("solid", fgColor=LIGHT)
        c.alignment = Alignment(horizontal="center", vertical="center")
    sheet.row_dimensions[row].height = 22
    row += 1
    receipts = [r for r in active_rows if _voucher_type(r) == "RECEIPT"]
    for r in receipts:
        vals = [
            str(r.get("party_name") or "—"),
            _payment_mode(r).title(),
            str(r.get("voucher_no") or "—"),
            str(r.get("voucher_date") or "")[:10],
            round(_row_amount(r), 2),
        ]
        for value, (from_col, to_col) in zip(vals, recv_spans):
            sheet.merge_cells(start_row=row, start_column=from_col, end_row=row, end_column=to_col)
            c = sheet.cell(row=row, column=from_col, value=value)
            c.font = Font(size=9)
            c.border = Border(bottom=Side(style="hair", color=BORDER))
            if from_col == 13:
                c.number_format = '#,##0.00'
                c.alignment = Alignment(horizontal="right", vertical="center")
            else:
                c.alignment = Alignment(horizontal="left", vertical="center")
        sheet.row_dimensions[row].height = 18
        row += 1
    if not receipts:
        sheet.cell(row=row, column=1, value="No active receipt vouchers in this filter.").font = Font(italic=True, size=9, color="64748B")
        row += 1
    return row


def export_vouchers_excel(
    rows: list[dict[str, Any]],
    institution: Any,
    filters: dict[str, Any],
) -> bytes:
    workbook = Workbook()
    workbook.creator = "IntelliAttend Accounts"
    workbook.created = tenant_now()
    sheet = workbook.active
    sheet.title = "Manage Vouchers"

    active_rows = [row for row in rows if not _is_cancelled(row)]
    cancelled_rows = [row for row in rows if _is_cancelled(row)]
    total_amount = sum(_row_amount(row) for row in active_rows)
    cancelled_amount = sum(_row_amount(row) for row in cancelled_rows)
    received_total = sum(_row_amount(row) for row in active_rows if _voucher_type(row) == "RECEIPT")

    first_row = _voucher_centered_header(
        sheet,
        ncols=len(REGISTER_COLUMNS),
        filters=filters,
        summary_boxes=(
            ("ACTIVE VOUCHERS", len(active_rows)),
            ("TOTAL SPENT / NET", _money(total_amount)),
            ("RECEIPTS (IN)", _money(received_total)),
            ("CANCELLED (EXCLUDED)", _money(cancelled_amount)),
        ),
        widths=[width for _, _, width in REGISTER_COLUMNS],
    )

    for row_index, row in enumerate(rows, start=first_row):
        is_cancelled = _is_cancelled(row)
        for column_index, (key, _, _) in enumerate(REGISTER_COLUMNS, start=1):
            value = _clean_remark(row.get(key)) if key == "description" else _cell(row.get(key), key)
            cell = sheet.cell(row=row_index, column=column_index, value=value)
            cell.font = Font(size=9, italic=is_cancelled, color="94A3B8" if is_cancelled else "000000")
            cell.alignment = Alignment(
                vertical="center",
                wrap_text=key in {"party_name", "description", "debit_account_name", "credit_account_name"},
            )
            cell.border = Border(bottom=Side(style="hair", color=BORDER))
            if is_cancelled:
                cell.fill = PatternFill("solid", fgColor="FEE2E2")
            elif row_index % 2 == 1:
                cell.fill = PatternFill("solid", fgColor=LIGHT)
            if key == "total_debit":
                cell.number_format = '#,##0.00'
                cell.alignment = Alignment(horizontal="right", vertical="center")
            if key in {"voucher_date", "cheque_date"} and isinstance(cell.value, date):
                cell.number_format = "dd-mm-yyyy"
        sheet.row_dimensions[row_index].height = 20

    total_row = first_row + len(rows)
    sheet.cell(
        row=total_row, column=1,
        value=f"TOTAL ({len(active_rows)} active \u2022 {len(cancelled_rows)} cancelled excluded)",
    )
    sheet.cell(row=total_row, column=7, value=total_amount)
    sheet.cell(row=total_row, column=7).number_format = '#,##0.00'
    _excel_total_row(sheet, total_row, len(REGISTER_COLUMNS))
    sheet.cell(row=total_row, column=7).alignment = Alignment(horizontal="right", vertical="center")

    last_row = _voucher_bottom_details(
        sheet, total_row, len(REGISTER_COLUMNS), rows, active_rows, cancelled_rows
    )

    # Centered faint IntelliAttend watermark on the register sheet
    watermark_row = first_row + max(2, min(12, len(rows) // 2))
    _excel_watermark(sheet, f"{get_column_letter(len(REGISTER_COLUMNS) // 2)}{watermark_row}")

    _excel_footer(
        sheet, last_row - 2, len(REGISTER_COLUMNS),
        left_text=f"Net Total (excl. cancelled): {_money(total_amount)}",
        right_text=f"{len(active_rows)} active / {len(cancelled_rows)} cancelled",
    )
    _excel_page_setup(sheet)

    _operations_summary_sheet(workbook, rows)
    _excel_watermark(workbook["Operations Summary"], "C10")
    _excel_page_setup(workbook["Operations Summary"])

    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _pdf_text(value: Any) -> str:
    text = str(value if value is not None else "—")
    text = text.replace("₹", "Rs.").replace("’", "'").replace("–", "-")
    text = "".join(char if 32 <= ord(char) < 127 else "?" for char in text)
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


# Helvetica AFM character widths (per 1000 units) for accurate text measuring.
_HELVETICA_WIDTHS = {
    **dict(zip("ABCDEFGHIJKLMNOPQRSTUVWXYZ", (667, 667, 722, 722, 667, 611, 778, 722, 278, 500, 667, 556, 833, 722, 778, 667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611))),
    **dict(zip("abcdefghijklmnopqrstuvwxyz", (556, 556, 500, 556, 556, 278, 556, 556, 222, 222, 500, 222, 833, 556, 556, 556, 556, 333, 500, 278, 556, 500, 722, 500, 500, 500))),
    **dict.fromkeys("0123456789", 556),
    " ": 278, ".": 278, ",": 278, ":": 278, "-": 333, "_": 556, "/": 278, "(": 333, ")": 333,
    "|": 260, "+": 584, "=": 584, "%": 889, "?": 556, "!": 278, "'": 222, '"': 355, "#": 556,
    "&": 667, "*": 389, "@": 975, "\u2022": 350,
}


def _text_width(text: Any, size: float, bold: bool = False) -> float:
    plain = str(text if text is not None else "").replace("\\(", "(").replace("\\ )", ")")
    factor = 1.06 if bold else 1.0
    return sum(_HELVETICA_WIDTHS.get(ch, 556) for ch in plain) / 1000.0 * size * factor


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
        self.institution_logo: tuple[bytes, int, int] | None = None

    def new_page(self) -> None:
        self.pages.append([])

    def text(
        self,
        value: Any,
        x: float,
        y: float,
        size: float = 9,
        bold: bool = False,
        color: tuple[float, float, float] | None = None,
    ) -> None:
        font = "F2" if bold else "F1"
        rgb = color if color is not None else (0.0, 0.0, 0.0)
        self.pages[-1].append(
            f"BT {rgb[0]:.3f} {rgb[1]:.3f} {rgb[2]:.3f} rg /{font} {size} Tf 1 0 0 1 {x:.2f} {y:.2f} Tm ({_pdf_text(value)}) Tj ET"
        )

    def right_text(
        self,
        value: Any,
        right: float,
        y: float,
        size: float = 9,
        bold: bool = False,
        color: tuple[float, float, float] | None = None,
    ) -> None:
        width = _text_width(value, size, bold)
        self.text(value, max(12.0, right - width), y, size, bold, color)

    def line(
        self, x1: float, y1: float, x2: float, y2: float,
        color: tuple[float, float, float] = (0.75, 0.78, 0.82), width: float = 0.6,
    ) -> None:
        self.pages[-1].append(
            f"{width:.2f} w {color[0]:.3f} {color[1]:.3f} {color[2]:.3f} RG {x1:.2f} {y1:.2f} m {x2:.2f} {y2:.2f} l S"
        )

    def image(self, x: float, y: float, width: float, height: float, opacity: float = 1.0, name: str = "Im1") -> None:
        """Paint the logo XObject at (x, y) sized width x height (y = bottom)."""
        if opacity < 1.0:
            self.pages[-1].append(f"q /GS0 gs {width:.2f} 0 0 {height:.2f} {x:.2f} {y:.2f} cm /{name} Do Q")
        else:
            self.pages[-1].append(f"q {width:.2f} 0 0 {height:.2f} {x:.2f} {y:.2f} cm /{name} Do Q")

    def watermark(self) -> None:
        """Faint centred IntelliAttend watermark (mark + two-tone wordmark)."""
        logo_w, logo_h = 170, 130
        self.image(
            (self.width - logo_w) / 2 - 40,
            self.height / 2 - 40,
            logo_w,
            logo_h,
            opacity=0.09,
            name="Im2",
        )
        size = 52
        first, second = "Intelli", "Attend"
        w1 = _text_width(first, size, bold=True)
        w2 = _text_width(second, size, bold=True)
        x0 = (self.width - (w1 + w2)) / 2 + 60
        y = self.height / 2 - 62
        self.pages[-1].append(
            f"q /GS0 gs BT 0.059 0.463 0.431 rg /F2 {size} Tf 1 0 0 1 {x0:.2f} {y:.2f} Tm ({first}) Tj ET Q"
        )
        self.pages[-1].append(
            f"q /GS0 gs BT 0.518 0.800 0.086 rg /F2 {size} Tf 1 0 0 1 {x0 + w1:.2f} {y:.2f} Tm ({second}) Tj ET Q"
        )

    def rect(self, x: float, y: float, width: float, height: float, line_width: float = 0.8) -> None:
        self.pages[-1].append(
            f"{line_width:.2f} w 0.09 0.16 0.33 RG {x:.2f} {y:.2f} m {x + width:.2f} {y:.2f} l "
            f"{x + width:.2f} {y + height:.2f} l {x:.2f} {y + height:.2f} l h S"
        )

    def rounded_rect(
        self, x: float, y: float, width: float, height: float, radius: float,
        line_width: float, rgb: tuple[float, float, float], fill: bool = False,
        stroke_rgb: tuple[float, float, float] | None = None,
    ) -> None:
        r = min(radius, width / 2, height / 2)
        k = r * 0.5523
        path = (
            f"{x + r:.2f} {y:.2f} m {x + width - r:.2f} {y:.2f} l "
            f"{x + width - r + k:.2f} {y:.2f} {x + width:.2f} {y + r - k:.2f} {x + width:.2f} {y + r:.2f} c "
            f"{x + width:.2f} {y + height - r:.2f} l "
            f"{x + width:.2f} {y + height - r + k:.2f} {x + width - r + k:.2f} {y + height:.2f} {x + width - r:.2f} {y + height:.2f} c "
            f"{x + r:.2f} {y + height:.2f} l "
            f"{x + r - k:.2f} {y + height:.2f} {x:.2f} {y + height - r + k:.2f} {x:.2f} {y + height - r:.2f} c "
            f"{x:.2f} {y + r:.2f} l "
            f"{x:.2f} {y + r - k:.2f} {x + r - k:.2f} {y:.2f} {x + r:.2f} {y:.2f} c h"
        )
        op = "B" if fill else "S"
        stroke = stroke_rgb if stroke_rgb is not None else rgb
        self.pages[-1].append(
            f"q {line_width:.2f} w {stroke[0]:.3f} {stroke[1]:.3f} {stroke[2]:.3f} RG "
            f"{rgb[0]:.3f} {rgb[1]:.3f} {rgb[2]:.3f} rg {path} {op} Q"
        )

    def triangle(self, x1: float, y1: float, x2: float, y2: float, x3: float, y3: float,
                 rgb: tuple[float, float, float]) -> None:
        self.pages[-1].append(
            f"q {rgb[0]:.3f} {rgb[1]:.3f} {rgb[2]:.3f} rg "
            f"{x1:.2f} {y1:.2f} m {x2:.2f} {y2:.2f} l {x3:.2f} {y3:.2f} l h f Q"
        )

    def centered_text(
        self, value: Any, y: float, size: float = 9, bold: bool = False,
        color: tuple[float, float, float] | None = None,
    ) -> None:
        text = str(value if value is not None else "")
        width = _text_width(text, size, bold)
        self.text(text, max(12.0, (self.width - width) / 2), y, size, bold=bold, color=color)

    def filled_rect(self, x: float, y: float, width: float, height: float,
                    rgb: tuple[float, float, float]) -> None:
        """Filled rectangle (y = bottom) for table header bands."""
        self.pages[-1].append(
            f"q {rgb[0]:.3f} {rgb[1]:.3f} {rgb[2]:.3f} rg {x:.2f} {y:.2f} {width:.2f} {height:.2f} re f Q"
        )

    def band(self, y: float, height: float) -> None:
        self.pages[-1].append(
            f"q 0.09 0.40 0.76 rg 0 {y:.2f} {self.width:.2f} {height:.2f} re f Q"
        )

    def build(self) -> bytes:
        logo = _jpeg_xobject_stream()
        color_logo = _color_logo_stream()
        page_numbers = [5 + index * 2 for index in range(len(self.pages))]
        objects: list[str] = [
            "<< /Type /Catalog /Pages 2 0 R >>",
            f"<< /Type /Pages /Kids [{' '.join(f'{number} 0 R' for number in page_numbers)}] /Count {len(self.pages)} >>",
            "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
            "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>",
        ]
        extra_resources = ""
        images: list[tuple[str, bytes, int, int]] = []
        if logo is not None:
            images.append(("Im1", logo[0], logo[1], logo[2]))
        if color_logo is not None:
            images.append(("Im2", color_logo[0], color_logo[1], color_logo[2]))
        if self.institution_logo is not None:
            images.append(("Im3", self.institution_logo[0], self.institution_logo[1], self.institution_logo[2]))
        image_base = 5 + len(self.pages) * 2
        if images:
            xobjects = " ".join(
                f"/{name} {image_base + idx} 0 R" for idx, (name, *_rest) in enumerate(images)
            )
            gs_number = image_base + len(images)
            extra_resources = f"/XObject << {xobjects} >> /ExtGState << /GS0 {gs_number} 0 R >>"
        for index, content in enumerate(self.pages):
            objects.append(
                f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {self.width:.2f} {self.height:.2f}] "
                f"/Resources << /Font << /F1 3 0 R /F2 4 0 R >> {extra_resources} >> /Contents {6 + index * 2} 0 R >>"
            )
            stream = "\n".join(content)
            objects.append(f"<< /Length {len(stream.encode('latin-1', 'replace'))} >>\nstream\n{stream}\nendstream")
        for name, data, lw, lh in images:
            objects.append(
                f"<< /Type /XObject /Subtype /Image /Width {lw} /Height {lh} "
                f"/ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode /Length {len(data)} >>\nstream\n"
                + data.decode("latin-1")
                + "\nendstream"
            )
        if images:
            objects.append("<< /Type /ExtGState /CA 0.09 /ca 0.09 >>")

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


# Admin Panel brand palette (teal-700 / lime-500), as in the frontend template.
TEAL_RGB = (0.059, 0.463, 0.431)
LIME_RGB = (0.518, 0.800, 0.086)
NAVY_RGB = (0.086, 0.188, 0.329)
GREY_RGB = (0.392, 0.451, 0.545)


def _session_label(institution: Any, session_date: Any) -> str:
    """Fiscal-style session label, e.g. "Session : 2026 - 27"."""
    try:
        start_month = int(getattr(institution, "fiscal_year_start_month", None) or 4)
    except (TypeError, ValueError):
        start_month = 4
    start_month = min(12, max(1, start_month))
    ref = datetime.now(UTC).astimezone()  # local date for fiscal-year label, tz-aware
    if session_date:
        try:
            ref = datetime.fromisoformat(str(session_date)[:10])
        except ValueError:
            pass
    start_year = ref.year if ref.month >= start_month else ref.year - 1
    return f"Session : {start_year} - {str(start_year + 1)[-2:]}"


def _header(
    pdf: _PdfBuilder, institution: Any, title: str, subtitle: str, session_date: Any = None
) -> float:
    """Standard letterhead (ledger-report reference template).

    Double rounded border; institute logo top-left with institute name
    beside it; document title top-right with subtitle and generated line;
    navy rule beneath. Returns the y coordinate where content starts.
    """
    w, h = pdf.width, pdf.height
    # Bottom-right echo border, main teal border, inner lime border.
    pdf.rounded_rect(19, 9, w - 28, h - 28, 12, 1.2, TEAL_RGB)
    pdf.rounded_rect(14, 14, w - 28, h - 28, 12, 1.8, TEAL_RGB)
    pdf.rounded_rect(20, 20, w - 40, h - 40, 9, 0.9, LIME_RGB)

    # Top-left: institute logo (fallback: IntelliAttend mark), divider,
    # then institute name block (all from the logged-in institution).
    inst_logo = _institution_logo_stream(institution)
    pdf.institution_logo = inst_logo
    if inst_logo is not None:
        _data, iw, ih = inst_logo
        scale = min(52 / iw, 40 / ih)
        dw, dh = iw * scale, ih * scale
        pdf.image(26 + (52 - dw) / 2, h - 68 + (40 - dh) / 2, dw, dh, name="Im3")
    elif _color_logo_stream() is not None:
        pdf.image(26, h - 68, 48, 37, name="Im2")

    pdf.line(86, h - 24, 86, h - 76, color=TEAL_RGB, width=1.2)
    lines = _institution_lines(institution)
    name = (lines[0] if lines else "IntelliAttend").upper()
    max_name_w = w - 96 - 320
    trimmed = name
    while len(trimmed) > 8 and _text_width(trimmed, 17, bold=True) > max_name_w:
        trimmed = trimmed[:-1]
    if len(trimmed) < len(name):
        trimmed = trimmed.rstrip() + "..."
    pdf.text(trimmed, 96, h - 44, 17, bold=True, color=NAVY_RGB)

    affiliation = getattr(institution, "affiliation_board", None)
    if affiliation:
        pdf.text(str(affiliation).upper()[:64], 96, h - 58, 9.5, bold=True, color=NAVY_RGB)
    elif len(lines) > 1:
        pdf.text(lines[1][:72], 96, h - 58, 9, color=GREY_RGB)
    pdf.text(_session_label(institution, session_date)[:64], 96, h - 70, 9.5, color=GREY_RGB)

    # Top-right: document title, subtitle (period/filters), generated line.
    pdf.right_text(str(title or "").upper(), w - 26, h - 40, 16, bold=True, color=NAVY_RGB)
    if subtitle:
        sub = str(subtitle)
        max_sub_chars = max(28, int(320 / 5.0))
        sub_lines = [sub[i : i + max_sub_chars] for i in range(0, len(sub), max_sub_chars)][:2]
        sub_y = h - 54
        for line in sub_lines:
            pdf.right_text(line, w - 26, sub_y, 9, color=GREY_RGB)
            sub_y -= 11
    generated = f"Generated: {tenant_now().strftime('%d/%m/%Y, %I:%M:%S %p')}"
    pdf.right_text(generated, w - 26, h - 78, 8, color=GREY_RGB)

    pdf.line(26, h - 86, w - 26, h - 86, color=NAVY_RGB, width=1.4)
    return h - 100


def _powered_by_footer(pdf: _PdfBuilder) -> None:
    """Standard footer: swoosh bottom-left; "powered by IntelliAttend"
    bottom-right with lime rules extending either side (reference template)."""
    pdf.triangle(26, 24, pdf.width * 0.36, 24, 26, 52, LIME_RGB)
    pdf.triangle(26, 24, pdf.width * 0.30, 24, 26, 42, TEAL_RGB)
    y = 30
    first, second = "powered by", "IntelliAttend"
    w1 = _text_width(first, 9)
    w2 = _text_width(second, 14, bold=True)
    end_x = pdf.width - 40
    start_x = end_x - w1 - 6 - w2
    pdf.line(pdf.width * 0.40, y + 3, start_x - 6, y + 3, color=LIME_RGB, width=1.2)
    pdf.text(first, start_x, y, 9, color=GREY_RGB)
    pdf.text(second, start_x + w1 + 6, y, 14, bold=True, color=TEAL_RGB)
    pdf.line(end_x + 6, y + 3, pdf.width - 26, y + 3, color=LIME_RGB, width=1.2)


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
        ("No", "voucher_no", 60),
        ("Date", "voucher_date", 52),
        ("Payee Type", "payee_type_name", 70),
        ("Payment To", "party_name", 90),
        ("Type", "voucher_type", 52),
        ("Debit", "debit_account_name", 100),
        ("Credit", "credit_account_name", 100),
        ("Amount", "total_debit", 64),
        ("Mode", "payment_mode", 52),
        ("Chq No", "cheque_no", 50),
        ("Status", "status", 56),
    )
    per_page = 20
    chunks = [rows[i : i + per_page] for i in range(0, len(rows), per_page)] or [[]]
    for page_index, chunk in enumerate(chunks):
        if page_index:
            pdf.new_page()
        top = _header(
            pdf,
            institution,
            "VOUCHER REGISTER",
            (f"{subtitle}   |   " if subtitle else "") + f"{counts} record(s)",
        )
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
        _powered_by_footer(pdf)
        pdf.text(f"Page {page_index + 1} of {len(chunks)}", 26, 48, 7)
    return pdf.build()


def voucher_pdf(voucher: dict[str, Any], institution: Any) -> bytes:
    """Single voucher on the standard reference slip template (A4 landscape)."""
    pdf = _PdfBuilder(width=842, height=595)
    pdf.new_page()
    type_map = {
        "PAYMENT": "PAYMENT VOUCHER",
        "RECEIPT": "VOUCHER RECEIVED",
        "CONTRA": "CONTRA VOUCHER",
        "JOURNAL": "JOURNAL VOUCHER",
        "DEBIT_NOTE": "DEBIT NOTE",
        "CREDIT_NOTE": "CREDIT NOTE",
    }
    voucher_title = (
        "FUEL PAYMENT VOUCHER"
        if voucher.get("source_domain") == "FUEL_ENTRY"
        else type_map.get(str(voucher.get("voucher_type") or ""), "VOUCHER")
    )
    y = _header(pdf, institution, voucher_title, "", voucher.get("voucher_date"))
    pdf.watermark()

    def slip_row(label: str, value: Any, x: float, colon_x: float, end_x: float, cur_y: float) -> float:
        pdf.text(label, x, cur_y, 11)
        pdf.text(":", colon_x, cur_y, 11)
        text_value = str(value if value not in (None, "") else "—")
        max_chars = max(8, int((end_x - (colon_x + 10)) / 6.2))
        if len(text_value) > max_chars:
            text_value = text_value[: max_chars - 3] + "..."
        pdf.text(text_value, colon_x + 10, cur_y, 11, bold=True)
        pdf.line(colon_x + 10, cur_y - 4, end_x, cur_y - 4, color=NAVY_RGB, width=0.7)
        return cur_y

    voucher_type = str(voucher.get("voucher_type") or "")
    party_label = (
        "Received From" if voucher_type == "RECEIPT"
        else "Paid To" if voucher_type == "PAYMENT"
        else "Party"
    )
    date_raw = str(voucher.get("voucher_date") or "")[:10]
    try:
        parsed = datetime.fromisoformat(date_raw)
        date_text = parsed.strftime("%d / %m / %Y")
    except ValueError:
        date_text = date_raw or "—"

    y -= 8
    slip_row("Voucher No.", voucher.get("voucher_no"), 26, 140, 520, y)
    slip_row("Date", date_text, 545, 590, 816, y)
    y -= 26
    slip_row(party_label, voucher.get("party_name"), 26, 140, 520, y)
    y -= 26
    slip_row("Amount (Rs.)", _money(voucher.get("total_debit")), 26, 140, 520, y)
    y -= 26
    words = voucher.get("amount_in_words") or amount_in_words(voucher.get("total_debit"))
    slip_row("Amount In Words", words, 26, 140, 520, y)
    y -= 26
    purpose = voucher.get("description") or " — ".join(
        str(part) for part in (voucher.get("head_name"), voucher.get("debit_account_name")) if part
    )
    slip_row("For", purpose, 26, 140, 520, y)
    y -= 30

    vehicle = voucher.get("vehicle") or {}
    fuel = voucher.get("fuel") or {}
    grid: list[tuple[str, Any]] = [
        ("Head of Account", voucher.get("head_name")),
        ("Debit Account", voucher.get("debit_account_name")),
        ("Credit Account", voucher.get("credit_account_name")),
        ("Payment Mode", voucher.get("payment_mode")),
        ("Payee Type", voucher.get("payee_type_name")),
        ("Cash / Bank Account", voucher.get("bank_account_name")),
        ("Transaction Type", voucher_type.replace("_", " ")),
        ("Cheque Number", voucher.get("cheque_no")),
        ("Cheque Date", voucher.get("cheque_date")),
        ("Bank Name", voucher.get("bank_name")),
        ("Reference No.", voucher.get("reference_no")),
        ("Status", voucher.get("status")),
        ("Created By", voucher.get("created_by_name") or voucher.get("created_by")),
    ]
    if vehicle:
        grid += [
            ("Vehicle Number", vehicle.get("vehicle_number")),
            ("Vehicle Name", vehicle.get("vehicle_name")),
            ("Vehicle Type", vehicle.get("vehicle_type")),
            ("Expense Category", vehicle.get("category_label") or vehicle.get("category")),
            ("Driver", vehicle.get("driver_name")),
        ]
    if fuel:
        grid += [
            ("Vehicle Number", fuel.get("vehicle_number")),
            ("Vehicle Name", fuel.get("vehicle_name")),
            ("Fuel Type", fuel.get("fuel_type")),
            ("Fuel Station", fuel.get("fuel_station")),
            ("Fuel Qty (L)", fuel.get("quantity_litres")),
            ("Rate per Litre", fuel.get("rate_per_litre")),
            ("Previous Reading", fuel.get("previous_reading")),
            ("Current Reading", fuel.get("current_reading")),
            ("Consumption (km/L)", fuel.get("consumption_per_litre")),
        ]
    grid = [(label, value) for label, value in grid if value not in (None, "")]
    for index in range(0, len(grid), 2):
        for col, (label, value) in enumerate(grid[index : index + 2]):
            x = 26 + col * 400
            pdf.text(f"{label}:", x, y, 8.5, bold=True)
            value_text = str(value)[:64]
            pdf.text(value_text, x + _text_width(f"{label}:", 8.5, bold=True) + 6, y, 8.5)
        y -= 15
    y -= 6

    pdf.text("Debit / Credit entries", 26, y, 10, bold=True)
    y -= 16
    pdf.text("Account", 26, y, 8, bold=True)
    pdf.text("Head", 330, y, 8, bold=True)
    pdf.text("Debit", 560, y, 8, bold=True)
    pdf.text("Credit", 690, y, 8, bold=True)
    pdf.line(26, y - 4, 816, y - 4)
    y -= 16
    for line in voucher.get("lines", []):
        pdf.text(str(line.get("account_name") or "")[:48], 26, y, 8)
        pdf.text(str(line.get("head_name") or line.get("head_code") or "")[:34], 330, y, 8)
        pdf.text(_money(line.get("debit")) if line.get("debit") else "-", 560, y, 8)
        pdf.text(_money(line.get("credit")) if line.get("credit") else "-", 690, y, 8)
        y -= 14
    pdf.line(26, y, 816, y)
    y -= 16
    pdf.text(f"Total: {_money(voucher.get('total_debit'))}", 560, y, 9, bold=True)

    # Amount box bottom-left; signatures to its right on the same baseline row.
    box_y = 48
    pdf.rounded_rect(26, box_y, 200, 30, 6, 1.4, TEAL_RGB)
    pdf.text("Rs.", 38, box_y + 11, 12, bold=True, color=TEAL_RGB)
    amount_text = f"{float(voucher.get('total_debit') or 0):,.2f}"
    pdf.text(amount_text, 216 - _text_width(amount_text, 11, bold=True), box_y + 11, 11, bold=True, color=NAVY_RGB)
    signature_y = box_y + 8
    labels = (
        "Received By" if voucher_type == "RECEIPT"
        else "Paid By" if voucher_type == "PAYMENT"
        else "Authorised Signatory"
    )
    for x, label in ((260, "Prepared By"), (450, "Verified By"), (640, labels)):
        pdf.line(x, signature_y, x + 160, signature_y, color=NAVY_RGB, width=0.8)
        text_w = _text_width(label, 8)
        pdf.text(label, x + (160 - text_w) / 2, signature_y - 12, 8)
    _powered_by_footer(pdf)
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
    workbook.created = tenant_now()
    sheet = workbook.active
    sheet.title = "Vehicle Expenses"

    count = len(VEHICLE_EXPENSE_COLUMNS)
    total_amount = sum(float(row.get("total_debit") or 0) for row in rows)
    first_row = apply_branded_excel_header(
        sheet,
        title="Vehicle Expense Register",
        ncols=count,
        institution=institution,
        scope=_vehicle_filter_text(filters, rows),
        period=f"{filters.get('date_from') or 'Beginning'} to {filters.get('date_to') or 'Today'}",
        summary_boxes=(("RECORDS", len(rows)), ("TOTAL AMOUNT", _money(total_amount))),
        columns=[heading for _, heading, _ in VEHICLE_EXPENSE_COLUMNS],
        widths=[width for _, _, width in VEHICLE_EXPENSE_COLUMNS],
    )

    for row_index, row in enumerate(rows, start=first_row):
        for column_index, (key, _, _) in enumerate(VEHICLE_EXPENSE_COLUMNS, start=1):
            value = row_index - first_row + 1 if key == "sno" else row.get(key)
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

    total_row = first_row + len(rows)
    sheet.cell(row=total_row, column=1, value=f"TOTAL ({len(rows)} records)")
    amount_col = [key for key, _, _ in VEHICLE_EXPENSE_COLUMNS].index("total_debit") + 1
    amount_cell = sheet.cell(row=total_row, column=amount_col, value=total_amount)
    amount_cell.number_format = "#,##0.00"
    amount_cell.alignment = Alignment(horizontal="right", vertical="center")
    _excel_total_row(sheet, total_row, count)
    _excel_footer(
        sheet, total_row, count,
        left_text=f"Total Amount: {_money(total_amount)}",
        right_text=f"{len(rows)} record(s)",
    )
    _excel_page_setup(sheet)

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
        top = _header(
            pdf,
            institution,
            "VEHICLE EXPENSE REGISTER",
            f"{subtitle}   |   {counts} record(s)",
        )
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
    workbook.created = tenant_now()
    sheet = workbook.active
    sheet.title = "Fuel Entry Register"

    count = len(FUEL_ENTRY_COLUMNS)
    total_quantity = sum(float(row.get("fuel_quantity") or 0) for row in rows)
    total_amount = sum(float(row.get("total_debit") or 0) for row in rows)
    avg_cost = (total_amount / total_quantity) if total_quantity else 0
    first_row = apply_branded_excel_header(
        sheet,
        title="Fuel Entry Register",
        ncols=count,
        institution=institution,
        scope=_fuel_filter_text(filters, rows),
        period=f"{filters.get('date_from') or 'Beginning'} to {filters.get('date_to') or 'Today'}",
        summary_boxes=(
            ("RECORDS", len(rows)),
            ("TOTAL QUANTITY (L)", f"{total_quantity:,.2f}"),
            ("TOTAL AMOUNT", _money(total_amount)),
            ("AVG COST / L", _money(avg_cost)),
        ),
        columns=[heading for _, heading, _ in FUEL_ENTRY_COLUMNS],
        widths=[width for _, _, width in FUEL_ENTRY_COLUMNS],
    )

    for row_index, row in enumerate(rows, start=first_row):
        for column_index, (key, _, _) in enumerate(FUEL_ENTRY_COLUMNS, start=1):
            value = row_index - first_row + 1 if key == "sno" else row.get(key)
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

    totals_row = first_row + len(rows)
    sheet.cell(row=totals_row, column=1, value=f"TOTAL ({len(rows)} records)")
    quantity_cell = sheet.cell(row=totals_row, column=6, value=total_quantity)
    amount_cell = sheet.cell(row=totals_row, column=7, value=total_amount)
    for cell in (quantity_cell, amount_cell):
        cell.number_format = "#,##0.00"
        cell.alignment = Alignment(horizontal="right", vertical="center")
    avg_cell = sheet.cell(row=totals_row, column=8, value=avg_cost)
    avg_cell.number_format = "#,##0.00"
    _excel_total_row(sheet, totals_row, count)
    _excel_footer(
        sheet, totals_row, count,
        left_text=f"Total Amount: {_money(total_amount)}",
        right_text=f"Qty {total_quantity:,.2f} L • {len(rows)} record(s)",
    )
    _excel_page_setup(sheet)
    output = io.BytesIO()
    workbook.save(output)
    return output.getvalue()


def export_fuel_report_excel(report: dict[str, Any], institution: Any = None) -> bytes:
    """Three-sheet Fuel Report workbook built from the generated report JSON."""
    workbook = Workbook()
    workbook.creator = "IntelliAttend Accounts"
    workbook.created = tenant_now()
    thin = Side(style="thin", color=BRAND_HEAD_BORDER)
    header_fill = PatternFill("solid", fgColor=BRAND_HEAD_FILL)
    header_font = Font(bold=True, size=10, color=BRAND_NAVY)

    def _title(sheet: Any, text: str, columns: int) -> None:
        # Branded letterhead (rows 1-4) for secondary sheets; content follows.
        return apply_branded_excel_header(
            sheet, title=text, ncols=columns, institution=institution,
            institution_name=inst_name,
        )

    def _headers(sheet: Any, labels: list[str], widths: list[int], row: int = 3) -> None:
        for index, (label, width) in enumerate(zip(labels, widths), start=1):
            cell = sheet.cell(row=row, column=index, value=label)
            cell.font = header_font
            cell.fill = header_fill
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            cell.border = Border(
                left=thin, right=thin, top=thin, bottom=thin
            )
            sheet.column_dimensions[get_column_letter(index)].width = width
        sheet.row_dimensions[row].height = 24

    details = workbook.active
    details.title = "Fuel Transaction Details"
    inst_name = _institution_name(institution)
    detail_columns = [
        ("Voucher No", "voucher_no", 16),
        ("Date", "date", 12),
        ("Vehicle No", "vehicle_no", 16),
        ("Fuel Type", "fuel_type", 12),
        ("Fuel Station", "fuel_station", 18),
        ("Driver", "driver_name", 16),
        ("Fuel Qty (L)", "quantity", 13),
        ("Reading", "reading", 13),
        ("Debit Account", "debit_account", 26),
        ("Credit Account", "credit_account", 26),
        ("Amount", "cost", 15),
        ("Payment Mode", "payment_mode", 16),
        ("Remarks", "remarks", 30),
    ]
    meta = report["meta"]
    summary = report["summary"]
    scope = (
        f"Branch: {meta['branch']}  •  Head: {meta['head']}  •  Account: {meta['account']}  •  "
        f"Vehicle: {meta.get('vehicle') or 'All Vehicles'}  •  Fuel: {meta.get('fuel_type') or 'All'}  •  "
        f"Station: {meta.get('fuel_station') or 'All'}  •  Driver: {meta.get('driver') or 'All'}"
    )
    first_row = apply_branded_excel_header(
        details,
        title="Fuel Report",
        ncols=len(detail_columns),
        institution=institution,
        scope=scope,
        period=f"{meta['date_from'] or 'Beginning'} to {meta['date_to'] or 'Today'}",
        generated_by=meta.get("generated_by"),
        summary_boxes=(
            ("TRANSACTIONS", summary["count"]),
            ("TOTAL QUANTITY (L)", f"{float(summary['total_quantity']):,.2f}"),
            ("TOTAL AMOUNT", _money(summary["total_amount"])),
            ("AVG COST / L", _money(summary["avg_cost_per_litre"])),
        ),
        columns=[label for label, _, _ in detail_columns],
        widths=[width for _, _, width in detail_columns],
    )
    for row_index, row in enumerate(report["rows"], start=first_row):
        for column_index, (_, key, _) in enumerate(detail_columns, start=1):
            value = row.get(key)
            if key == "date" and isinstance(value, str):
                try:
                    value = date.fromisoformat(value[:10])
                except ValueError:
                    pass
            if key in {"quantity", "reading", "cost"}:
                value = float(value or 0)
            cell = details.cell(row=row_index, column=column_index, value=value)
            cell.font = Font(size=9)
            cell.alignment = Alignment(vertical="center", wrap_text=key in {"remarks", "debit_account", "credit_account"})
            if key == "date":
                cell.number_format = "dd-mm-yyyy"
            if key in {"quantity", "reading", "cost"}:
                cell.number_format = "#,##0.00"
            if key == "cost":
                cell.alignment = Alignment(horizontal="right", vertical="center")
    total_row = first_row + len(report["rows"])
    details.cell(row=total_row, column=1, value=f"TOTAL ({summary['count']} transactions)")
    _keys = [key for _, key, _ in detail_columns]
    qty_col = _keys.index("quantity") + 1
    amt_col = _keys.index("cost") + 1
    details.cell(row=total_row, column=qty_col, value=float(summary["total_quantity"])).number_format = "#,##0.00"
    details.cell(row=total_row, column=amt_col, value=float(summary["total_amount"])).number_format = "#,##0.00"
    _excel_total_row(details, total_row, len(detail_columns))
    _excel_footer(
        details, total_row, len(detail_columns),
        left_text=f"Total Amount: {_money(summary['total_amount'])}",
        right_text=f"Qty {float(summary['total_quantity']):,.2f} L • {summary['count']} transaction(s)",
    )
    _excel_page_setup(details)

    summary_sheet = workbook.create_sheet("Fuel Summary")
    meta_start = _title(summary_sheet, "Fuel Report — Summary", 4)
    summary_sheet.column_dimensions["A"].width = 34
    summary_sheet.column_dimensions["B"].width = 22
    summary_sheet.column_dimensions["C"].width = 22
    summary_sheet.column_dimensions["D"].width = 22
    for offset, (label, value) in enumerate(meta.items(), start=meta_start):
        summary_sheet.cell(row=offset, column=1, value=str(label).replace("_", " ").title()).font = Font(bold=True)
        summary_sheet.cell(row=offset, column=2, value=str(value))
    start = meta_start + len(meta) + 1
    _headers(summary_sheet, ["Metric", "Value", "Metric", "Value"], [34, 22, 22, 22], row=start)
    metrics = [
        ("Total Transactions", summary["count"]),
        ("Total Fuel Quantity (L)", float(summary["total_quantity"])),
        ("Total Fuel Expenses", float(summary["total_amount"])),
        ("Average Cost Per Litre", float(summary["avg_cost_per_litre"])),
        ("Average Mileage (km/L)", float(summary.get("average_mileage") or 0)),
        ("Cash Payments Total", float(summary["cash_total"])),
        ("Bank Payments Total", float(summary["bank_total"])),
    ]
    for index, (label, value) in enumerate(metrics, start=start + 1):
        summary_sheet.cell(row=index, column=1, value=label).font = Font(bold=True)
        cell = summary_sheet.cell(row=index, column=2, value=value)
        cell.number_format = "#,##0.00" if isinstance(value, float) else "0"
    for index, row in enumerate(report["payment_mode_wise"], start=start + 1):
        summary_sheet.cell(row=index, column=3, value=row["label"]).font = Font(bold=True)
        summary_sheet.cell(row=index, column=4, value=float(row["total"])).number_format = "#,##0.00"

    account_sheet = workbook.create_sheet("Account Summary")
    acct_first = apply_branded_excel_header(
        account_sheet,
        title="Fuel Report — Account Summary",
        ncols=4,
        institution=institution,
        institution_name=inst_name,
        columns=["Account", "Transactions", "Fuel Qty (L)", "Total Expenditure"],
        widths=[34, 16, 16, 20],
    )
    for row_index, row in enumerate(report["account_wise"], start=acct_first):
        account_sheet.cell(row=row_index, column=1, value=row["label"])
        account_sheet.cell(row=row_index, column=2, value=row["count"])
        account_sheet.cell(row=row_index, column=3, value=float(row["quantity"])).number_format = "#,##0.00"
        account_sheet.cell(row=row_index, column=4, value=float(row["total"])).number_format = "#,##0.00"
    last = acct_first + len(report["account_wise"])
    account_sheet.cell(row=last, column=1, value="TOTAL")
    account_sheet.cell(row=last, column=2, value=summary["count"])
    account_sheet.cell(row=last, column=3, value=float(summary["total_quantity"])).number_format = "#,##0.00"
    account_sheet.cell(row=last, column=4, value=float(summary["total_amount"])).number_format = "#,##0.00"
    _excel_total_row(account_sheet, last, 4)
    _excel_footer(
        account_sheet, last, 4,
        left_text=f"Total Amount: {_money(summary['total_amount'])}",
        right_text=f"{summary['count']} transaction(s)",
    )
    _excel_page_setup(account_sheet)
    _excel_page_setup(summary_sheet)

    output = io.BytesIO()
    workbook.save(output)
    return output.getvalue()


def export_fuel_report_pdf(report: dict[str, Any], institution: Any) -> bytes:
    """A4 landscape print/PDF fallback for the generated Fuel Report."""
    pdf = _PdfBuilder(width=842, height=595)
    pdf.new_page()
    meta = report["meta"]
    subtitle = (
        f"Branch: {meta['branch']}  |  Head: {meta['head']}  |  Account: {meta['account']}  |  "
        f"Vehicle: {meta.get('vehicle') or 'All'}  |  Fuel: {meta.get('fuel_type') or 'All'}  |  "
        f"Station: {meta.get('fuel_station') or 'All'}  |  Driver: {meta.get('driver') or 'All'}  |  "
        f"{meta['date_from'] or '—'} to {meta['date_to'] or '—'}"
    )
    y = _header(pdf, institution, "FUEL REPORT", subtitle)
    pdf.watermark()
    pdf.text(f"Generated: {meta['generated_at'][:19].replace('T', ' ')} by {meta['generated_by']}", 18, y, 8)
    y -= 18
    columns = (
        ("Voucher", 56, "voucher_no"),
        ("Date", 46, "date"),
        ("Vehicle", 62, "vehicle_no"),
        ("Fuel", 38, "fuel_type"),
        ("Station", 76, "fuel_station"),
        ("Driver", 56, "driver_name"),
        ("Qty", 36, "quantity"),
        ("Reading", 46, "reading"),
        ("Debit A/c", 92, "debit_account"),
        ("Credit A/c", 92, "credit_account"),
        ("Amount", 54, "cost"),
        ("Mode", 48, "payment_mode"),
    )
    total_w = sum(col[1] for col in columns)
    band_top = y - 14
    pdf.filled_rect(18, band_top, total_w, 14, (0.859, 0.914, 0.965))
    x = 18
    for heading, width, _ in columns:
        pdf.text(heading, x + 4, y - 5, 7, bold=True, color=NAVY_RGB)
        x += width
    pdf.line(18, band_top, 18 + total_w, band_top, color=NAVY_RGB, width=0.8)
    pdf.line(18, y, 18 + total_w, y, color=NAVY_RGB, width=0.8)
    y -= 20
    page_no = 1
    for row in report["rows"]:
        if y < 70:
            pdf.right_text(f"Page {page_no}", 824, 34, 8)
            pdf.new_page()
            page_no += 1
            y = _header(pdf, institution, "FUEL REPORT (CONT.)", subtitle)
            pdf.watermark()
        x = 18
        for _, width, key in columns:
            value = row.get(key)
            if key in {"quantity", "reading", "cost"}:
                value = _money(value)
            else:
                value = _pdf_text(value)
            pdf.text(str(value)[: max(6, int(width / 4.2))], x, y, 6.6)
            x += width
        pdf.line(18, y - 3, 18 + sum(col[1] for col in columns), y - 3)
        y -= 14
    summary = report["summary"]
    y -= 8
    pdf.text(
        f"Transactions: {summary['count']}   Quantity: {summary['total_quantity']} L   "
        f"Amount: {_money(summary['total_amount'])}",
        18,
        y,
        9,
        bold=True,
    )
    y -= 14
    pdf.text(
        f"Avg cost/L: {_money(summary['avg_cost_per_litre'])}   "
        f"Cash: {_money(summary['cash_total'])}   Bank: {_money(summary['bank_total'])}",
        18,
        y,
        8,
    )
    pdf.line(18, 56, 380, 56)
    pdf.line(420, 56, 782, 56)
    pdf.text("Prepared By", 18, 46, 8)
    pdf.text("Authorised Signatory", 420, 46, 8)
    _powered_by_footer(pdf)
    pdf.right_text(f"Page {page_no}", 824, 34, 8)
    return pdf.build()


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
        top = _header(
            pdf,
            institution,
            "FUEL ENTRY REGISTER",
            f"{subtitle}   |   {len(rows)} record(s)",
        )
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


# ── To Be Cleared Cheques ────────────────────────────────────────────────────
CHEQUE_COLUMNS: tuple[tuple[str, str, int], ...] = (
    ("admission_no", "Admission No", 14),
    ("student_name", "Student Name", 22),
    ("ack_no", "Ack.No", 14),
    ("ack_date", "Ack.Date", 12),
    ("cheque_no", "Cheque No", 14),
    ("cheque_date", "Cheque Date", 12),
    ("clearance_date", "Clearance Date", 13),
    ("bank_name", "Bank Name", 20),
    ("amount", "Amount", 14),
    ("narration", "Narration", 30),
    ("firm", "Firm", 16),
)


def export_cheques_excel(report: dict[str, Any], institution: Any) -> bytes:
    """To Be Cleared Cheques workbook: details + summary sheets."""
    workbook = Workbook()
    workbook.creator = "IntelliAttend Accounts"
    workbook.created = tenant_now()
    details = workbook.active
    details.title = "To Be Cleared Cheques"
    rows = report.get("items") or []
    _summary = report.get("summary") or {}
    first_row = apply_branded_excel_header(
        details,
        title="To Be Cleared Cheques",
        ncols=len(CHEQUE_COLUMNS),
        institution=institution,
        scope=f"As On Date: {report.get('as_on') or '—'}  •  Firm: {report.get('firm_label') or 'All'}",
        summary_boxes=(
            ("TOTAL CHEQUES", len(rows)),
            ("TOTAL AMOUNT", _money(report.get("total_amount"))),
            ("PENDING", _summary.get("pending_count", 0)),
            ("PENDING AMOUNT", _money(_summary.get("pending_amount"))),
        ),
        columns=[label for _, label, _ in CHEQUE_COLUMNS],
        widths=[width for _, _, width in CHEQUE_COLUMNS],
    )
    for row_index, row in enumerate(rows, start=first_row):
        for column_index, (key, _, _) in enumerate(CHEQUE_COLUMNS, start=1):
            value = row.get(key)
            if key in {"ack_date", "cheque_date", "clearance_date"} and value:
                try:
                    value = date.fromisoformat(str(value)[:10])
                except ValueError:
                    pass
            if key == "amount":
                value = float(value or 0)
            cell = details.cell(row=row_index, column=column_index, value=value)
            cell.font = Font(size=9)
            cell.alignment = Alignment(
                vertical="center",
                horizontal="right" if key == "amount" else "left",
                wrap_text=key in {"narration", "student_name"},
            )
            if key in {"ack_date", "cheque_date", "clearance_date"} and value:
                cell.number_format = "dd-mm-yyyy"
            if key == "amount":
                cell.number_format = "#,##0.00"
    total_row = first_row + len(rows)
    details.cell(row=total_row, column=1, value=f"TOTAL ({len(rows)} cheques)")
    details.cell(row=total_row, column=9, value=float(report.get("total_amount") or 0)).number_format = "#,##0.00"
    _excel_total_row(details, total_row, len(CHEQUE_COLUMNS))
    _excel_footer(
        details, total_row, len(CHEQUE_COLUMNS),
        left_text=f"Total Amount: {_money(report.get('total_amount'))}",
        right_text=f"{len(rows)} cheque(s)",
    )
    _excel_page_setup(details)

    summary_sheet = workbook.create_sheet("Cheque Summary")
    sum_first = apply_branded_excel_header(
        summary_sheet,
        title="To Be Cleared Cheques — Summary",
        ncols=3,
        institution=institution,
        scope=f"As On Date: {report.get('as_on') or '—'}  •  Firm: {report.get('firm_label') or 'All'}",
        widths=[30, 16, 18],
    )
    summary = report.get("summary") or {}
    metric_rows = [
        ("Total Pending Cheques", summary.get("pending_count", 0), float(summary.get("pending_amount") or 0)),
        ("Submitted for Clearance", summary.get("submitted_count", 0), float(summary.get("submitted_amount") or 0)),
        ("Cleared Cheques", summary.get("cleared_count", 0), float(summary.get("cleared_amount") or 0)),
        ("Bounced Cheques", summary.get("bounced_count", 0), float(summary.get("bounced_amount") or 0)),
        ("On Hold Cheques", summary.get("on_hold_count", 0), 0.0),
    ]
    for index, (label, count, amount) in enumerate(metric_rows, start=sum_first):
        summary_sheet.cell(row=index, column=1, value=label).font = Font(bold=True)
        summary_sheet.cell(row=index, column=2, value=count)
        cell = summary_sheet.cell(row=index, column=3, value=amount)
        cell.number_format = "#,##0.00"
    firm_start = sum_first + len(metric_rows) + 2
    summary_sheet.cell(row=firm_start - 1, column=1, value="Firm-wise Summary").font = Font(bold=True, size=11)
    for index, row in enumerate(report.get("firm_wise") or [], start=firm_start):
        summary_sheet.cell(row=index, column=1, value=row.get("firm"))
        summary_sheet.cell(row=index, column=2, value=row.get("count"))
        summary_sheet.cell(row=index, column=3, value=float(row.get("amount") or 0)).number_format = "#,##0.00"
    bank_start = firm_start + len(report.get("firm_wise") or []) + 2
    summary_sheet.cell(row=bank_start - 1, column=1, value="Bank-wise Summary").font = Font(bold=True, size=11)
    for index, row in enumerate(report.get("bank_wise") or [], start=bank_start):
        summary_sheet.cell(row=index, column=1, value=row.get("bank"))
        summary_sheet.cell(row=index, column=2, value=row.get("count"))
        summary_sheet.cell(row=index, column=3, value=float(row.get("amount") or 0)).number_format = "#,##0.00"

    output = io.BytesIO()
    workbook.save(output)
    return output.getvalue()


def export_cheques_pdf(report: dict[str, Any], institution: Any) -> bytes:
    """A4 landscape print/PDF of the To Be Cleared Cheques list."""
    pdf = _PdfBuilder(width=842, height=595)
    pdf.new_page()
    subtitle = (
        f"As On Date: {report.get('as_on') or '—'}   |   Firm: {report.get('firm_label') or 'All'}"
    )
    y = _header(pdf, institution, "TO BE CLEARED CHEQUES", subtitle)
    pdf.watermark()
    pdf.text(
        f"Generated: {tenant_now().strftime('%d-%m-%Y %H:%M')}",
        18, y, 8,
    )
    y -= 18
    columns = (
        ("Adm No", 78, "admission_no"),
        ("Student", 112, "student_name"),
        ("Ack No", 70, "ack_no"),
        ("Ack Date", 58, "ack_date"),
        ("Cheque No", 74, "cheque_no"),
        ("Cheque Date", 62, "cheque_date"),
        ("Clearance", 62, "clearance_date"),
        ("Bank", 96, "bank_name"),
        ("Amount", 66, "amount"),
        ("Firm", 84, "firm"),
    )
    x = 18
    for heading, width, _ in columns:
        pdf.text(heading, x, y, 7, bold=True)
        x += width
    pdf.line(18, y - 4, 18 + sum(column[1] for column in columns), y - 4)
    y -= 16
    page_no = 1
    rows = report.get("items") or []
    for row in rows:
        if y < 70:
            pdf.right_text(f"Page {page_no}", 824, 34, 8)
            pdf.new_page()
            page_no += 1
            y = _header(pdf, institution, "TO BE CLEARED CHEQUES (CONT.)", subtitle)
            pdf.watermark()
        x = 18
        for _, width, key in columns:
            value = row.get(key)
            if key == "amount":
                value = _money(value)
            else:
                value = _pdf_text(value)
            pdf.text(value[: max(6, int(width / 4.2))], x, y, 6.6)
            x += width
        pdf.line(18, y - 3, 18 + sum(column[1] for column in columns), y - 3)
        y -= 14
    pdf.text(f"Total cheques: {len(rows)}", 18, y - 10, 9, bold=True)
    pdf.text(f"Total amount: {_money(report.get('total_amount'))}", 180, y - 10, 9, bold=True)
    pdf.line(18, 56, 380, 56)
    pdf.line(420, 56, 782, 56)
    pdf.text("Prepared By", 18, 46, 8)
    pdf.text("Authorised Signatory", 420, 46, 8)
    _powered_by_footer(pdf)
    pdf.right_text(f"Page {page_no}", 824, 34, 8)
    return pdf.build()


# ── Sent for Clearance ───────────────────────────────────────────────────────
SENT_CHEQUE_COLUMNS: tuple[tuple[str, str, int], ...] = (
    ("admission_no", "Admission No", 14),
    ("student_name", "Student Name", 22),
    ("ack_no", "Ack.No", 14),
    ("ack_date", "Ack.Date", 12),
    ("cheque_no", "Cheque No", 14),
    ("cheque_date", "Cheque Date", 12),
    ("bank_name", "Bank Name", 20),
    ("amount", "Amount", 14),
    ("narration", "Narration", 28),
    ("firm", "Firm", 16),
    ("cheque_reason", "Cheque Reason", 22),
)


def export_sent_cheques_excel(report: dict[str, Any], institution: Any) -> bytes:
    """Sent for Clearance workbook: cheque details + bank summary."""
    workbook = Workbook()
    workbook.creator = "IntelliAttend Accounts"
    workbook.created = tenant_now()
    details = workbook.active
    details.title = "Sent for Clearance"
    rows = report.get("items") or []
    _summary = report.get("summary") or {}
    first_row = apply_branded_excel_header(
        details,
        title="Sent for Clearance Cheques",
        ncols=len(SENT_CHEQUE_COLUMNS),
        institution=institution,
        scope=f"As On Date: {report.get('as_on') or '—'}  •  Firm: {report.get('firm_label') or 'All'}",
        summary_boxes=(
            ("TOTAL CHEQUES", len(rows)),
            ("TOTAL AMOUNT", _money(report.get("total_amount"))),
            ("AWAITING CLEARANCE", _summary.get("awaiting_count", 0)),
            ("AWAITING AMOUNT", _money(_summary.get("awaiting_amount"))),
        ),
        columns=[label for _, label, _ in SENT_CHEQUE_COLUMNS],
        widths=[width for _, _, width in SENT_CHEQUE_COLUMNS],
    )
    for row_index, row in enumerate(rows, start=first_row):
        for column_index, (key, _, _) in enumerate(SENT_CHEQUE_COLUMNS, start=1):
            value = row.get(key)
            if key in {"ack_date", "cheque_date"} and value:
                try:
                    value = date.fromisoformat(str(value)[:10])
                except ValueError:
                    pass
            if key == "amount":
                value = float(value or 0)
            cell = details.cell(row=row_index, column=column_index, value=value)
            cell.font = Font(size=9)
            cell.alignment = Alignment(
                vertical="center",
                horizontal="right" if key == "amount" else "left",
                wrap_text=key in {"narration", "student_name", "cheque_reason"},
            )
            if key in {"ack_date", "cheque_date"} and value:
                cell.number_format = "dd-mm-yyyy"
            if key == "amount":
                cell.number_format = "#,##0.00"
    total_row = first_row + len(rows)
    details.cell(row=total_row, column=1, value=f"TOTAL ({len(rows)} cheques)")
    details.cell(row=total_row, column=8, value=float(report.get("total_amount") or 0)).number_format = "#,##0.00"
    _excel_total_row(details, total_row, len(SENT_CHEQUE_COLUMNS))
    _excel_footer(
        details, total_row, len(SENT_CHEQUE_COLUMNS),
        left_text=f"Total Amount: {_money(report.get('total_amount'))}",
        right_text=f"{len(rows)} cheque(s)",
    )
    _excel_page_setup(details)

    summary_sheet = workbook.create_sheet("Clearance Summary")
    sum_first = apply_branded_excel_header(
        summary_sheet,
        title="Sent for Clearance — Summary",
        ncols=3,
        institution=institution,
        scope=f"As On Date: {report.get('as_on') or '—'}  •  Firm: {report.get('firm_label') or 'All'}",
        widths=[34, 16, 20],
    )
    summary = report.get("summary") or {}
    metric_rows = [
        ("Awaiting Clearance", summary.get("awaiting_count", 0), float(summary.get("awaiting_amount") or 0)),
        ("Cleared", summary.get("cleared_count", 0), float(summary.get("cleared_amount") or 0)),
        ("Bounced / Returned", summary.get("bounced_count", 0), float(summary.get("bounced_amount") or 0)),
        ("On Hold", summary.get("on_hold_count", 0), 0.0),
    ]
    for index, (label, count, amount) in enumerate(metric_rows, start=sum_first):
        summary_sheet.cell(row=index, column=1, value=label).font = Font(bold=True)
        summary_sheet.cell(row=index, column=2, value=count)
        summary_sheet.cell(row=index, column=3, value=amount).number_format = "#,##0.00"
    bank_start = sum_first + len(metric_rows) + 2
    summary_sheet.cell(row=bank_start - 1, column=1, value="Bank-wise Summary").font = Font(bold=True, size=11)
    for index, row in enumerate(report.get("bank_wise") or [], start=bank_start):
        summary_sheet.cell(row=index, column=1, value=row.get("bank"))
        summary_sheet.cell(row=index, column=2, value=row.get("count"))
        summary_sheet.cell(row=index, column=3, value=float(row.get("amount") or 0)).number_format = "#,##0.00"

    output = io.BytesIO()
    workbook.save(output)
    return output.getvalue()


def export_sent_cheques_pdf(report: dict[str, Any], institution: Any) -> bytes:
    """A4 landscape print/PDF of the Sent for Clearance list."""
    pdf = _PdfBuilder(width=842, height=595)
    pdf.new_page()
    subtitle = (
        f"As On Date: {report.get('as_on') or '—'}   |   Firm: {report.get('firm_label') or 'All'}"
    )
    y = _header(pdf, institution, "SENT FOR CLEARANCE CHEQUES", subtitle)
    pdf.watermark()
    pdf.text(f"Generated: {tenant_now().strftime('%d-%m-%Y %H:%M')}", 18, y, 8)
    y -= 18
    columns = (
        ("Adm No", 76, "admission_no"),
        ("Student", 110, "student_name"),
        ("Ack No", 66, "ack_no"),
        ("Ack Date", 56, "ack_date"),
        ("Cheque No", 72, "cheque_no"),
        ("Cheque Date", 60, "cheque_date"),
        ("Bank", 92, "bank_name"),
        ("Amount", 64, "amount"),
        ("Firm", 78, "firm"),
        ("Cheque Reason", 90, "cheque_reason"),
    )
    x = 18
    for heading, width, _ in columns:
        pdf.text(heading, x, y, 7, bold=True)
        x += width
    pdf.line(18, y - 4, 18 + sum(column[1] for column in columns), y - 4)
    y -= 16
    page_no = 1
    rows = report.get("items") or []
    for row in rows:
        if y < 70:
            pdf.right_text(f"Page {page_no}", 824, 34, 8)
            pdf.new_page()
            page_no += 1
            y = _header(pdf, institution, "SENT FOR CLEARANCE (CONT.)", subtitle)
            pdf.watermark()
        x = 18
        for _, width, key in columns:
            value = row.get(key)
            if key == "amount":
                value = _money(value)
            else:
                value = _pdf_text(value)
            pdf.text(value[: max(6, int(width / 4.2))], x, y, 6.6)
            x += width
        pdf.line(18, y - 3, 18 + sum(column[1] for column in columns), y - 3)
        y -= 14
    pdf.text(f"Total cheques: {len(rows)}", 18, y - 10, 9, bold=True)
    pdf.text(f"Total amount: {_money(report.get('total_amount'))}", 180, y - 10, 9, bold=True)
    pdf.line(18, 56, 380, 56)
    pdf.line(420, 56, 782, 56)
    pdf.text("Prepared By", 18, 46, 8)
    pdf.text("Authorised Signatory", 420, 46, 8)
    _powered_by_footer(pdf)
    pdf.right_text(f"Page {page_no}", 824, 34, 8)
    return pdf.build()


def export_cheque_receipt_pdf(receipt: dict[str, Any], institution: Any) -> bytes:
    """A4 portrait fee receipt for a cleared cheque (print / download)."""
    pdf = _PdfBuilder(width=595, height=842)
    pdf.new_page()
    cancelled = receipt.get("status") == "CANCELLED"
    subtitle = f"{receipt.get('number') or ''}  |  {(receipt.get('receipt_date') or '')[:10]}"
    if cancelled:
        subtitle += "  |  CANCELLED"
    y = _header(pdf, institution, "FEE RECEIPT", subtitle, receipt.get("receipt_date"))
    pdf.watermark()
    y -= 6
    pdf.text(f"Receipt No: {receipt.get('number') or '—'}", 24, y, 10, bold=True)
    pdf.right_text(
        f"Receipt Date: {(receipt.get('receipt_date') or '')[:10]}", pdf.width - 24, y, 9
    )
    y -= 20
    pdf.text(f"Student: {receipt.get('student_name') or 'N/A'}", 24, y, 9)
    pdf.right_text(f"Admission No: {receipt.get('admission_no') or 'N/A'}", pdf.width - 24, y, 9)
    y -= 16
    pdf.text(f"Fee Head: {receipt.get('head') or 'General'}   Firm: {receipt.get('firm') or 'Unassigned'}", 24, y, 9)
    y -= 16
    pdf.text(f"Payment Mode: CHEQUE   Transaction Status: {receipt.get('status') or 'CLEARED'}", 24, y, 9)
    y -= 16
    pdf.text(f"Acknowledgement No: {receipt.get('acknowledgement_number') or 'N/A'}", 24, y, 9)

    y -= 28
    pdf.line(24, y + 10, pdf.width - 24, y + 10)
    pdf.text("Cheque Details", 24, y - 4, 10, bold=True)
    y -= 22
    for label, value in (
        ("Cheque No", receipt.get("cheque_no")),
        ("Bank Name", receipt.get("bank_name")),
        ("Cheque Date", receipt.get("cheque_date")),
        ("Clearance Date", receipt.get("clearance_date")),
    ):
        pdf.text(f"{label}: {value or 'N/A'}", 24, y, 9)
        y -= 15

    y -= 14
    pdf.band(y - 26, 30)
    pdf.text("Amount Received", 30, y - 16, 11)
    pdf.right_text(f"Rs. {float(receipt.get('amount') or 0):,.2f}", pdf.width - 30, y - 18, 13, bold=True)

    y -= 60
    pdf.text(
        "This receipt is issued after the bank confirmed clearance of the cheque above.",
        24, y, 8,
    )
    if cancelled:
        pdf.text("This receipt was cancelled because the cheque was returned by the bank.", 24, y - 14, 8)

    pdf.line(24, 110, 260, 110)
    pdf.line(335, 110, 571, 110)
    pdf.text("Accounts Officer", 24, 98, 8)
    pdf.text("Authorised Signatory", 335, 98, 8)
    _powered_by_footer(pdf)
    pdf.right_text("Page 1", pdf.width - 24, 40, 8)
    return pdf.build()


# ── Ledger Report ───────────────────────────────────────────────────────────
LEDGER_COLUMNS: tuple[tuple[str, str, int], ...] = (
    ("date", "Date", 12),
    ("voucher_no", "Voucher No", 16),
    ("transaction_type", "Transaction Type", 15),
    ("reference_no", "Reference No", 18),
    ("particulars", "Particulars", 34),
    ("debit", "Debit", 14),
    ("credit", "Credit", 14),
    ("running_natural", "Balance", 14),
    ("narration", "Narration", 30),
)


def _balance_suffix(nature: str | None, natural: float) -> str:
    if nature is None:
        return "Dr" if natural >= 0 else "Cr"
    if natural >= 0:
        return "Dr" if nature == "DEBIT" else "Cr"
    return "Cr" if nature == "DEBIT" else "Dr"


def _balance_text(value: float, nature: str | None) -> str:
    natural = value if nature in (None, "DEBIT") else -value
    return f"{abs(natural):,.2f} {_balance_suffix(nature, natural)}"


def _excel_letterhead_image(institution: Any):
    """Institution logo (fallback: IntelliAttend mark) sized for the Excel letterhead."""
    stream = _institution_logo_stream(institution) or _color_logo_stream()
    if stream is None:
        return None
    try:
        from openpyxl.drawing.image import Image as ExcelImage

        data, width, height = stream
        image = ExcelImage(io.BytesIO(data))
        scale = min(52 / width, 40 / height, 1.0)
        image.width = max(1, round(width * scale))
        image.height = max(1, round(height * scale))
        return image
    except Exception:
        return None


def export_ledger_excel(report: dict[str, Any], institution: Any) -> bytes:
    """Ledger workbook mirroring the standard Ledger print template.

    Same letterhead (institute block left, title/period/generated right, navy
    rule), summary boxes, light-blue table header, footer totals and
    signatures as the PDF export; only the data changes.
    """
    from openpyxl.worksheet.properties import PageSetupProperties

    workbook = Workbook()
    workbook.creator = "IntelliAttend Accounts"
    workbook.created = tenant_now()
    meta = report.get("meta") or {}
    nature = meta.get("nature")

    navy = "163054"
    teal = "0F766E"
    lime = "84CC16"
    grey = "64748B"
    box_fill = PatternFill("solid", fgColor="DCE9F7")
    box_side = Side(style="thin", color="7FA8D9")
    box_border = Border(left=box_side, right=box_side, top=box_side, bottom=box_side)
    head_fill = PatternFill("solid", fgColor="D9E8F5")
    head_side = Side(style="thin", color="A9C3DE")
    head_border = Border(left=head_side, right=head_side, top=head_side, bottom=head_side)
    row_side = Side(style="thin", color="D9E1EA")
    row_border = Border(left=row_side, right=row_side, top=row_side, bottom=row_side)

    sheet = workbook.active
    sheet.title = "Ledger Report"
    sheet.sheet_view.showGridLines = False
    last_col = len(LEDGER_COLUMNS)

    for index, width in enumerate([12, 15, 15, 18, 28, 14, 14, 14, 28], start=1):
        sheet.column_dimensions[get_column_letter(index)].width = width

    def style_range(row, col_from, col_to, *, fill=None, border=None, font=None, align=None, number_format=None):
        for col in range(col_from, col_to + 1):
            cell = sheet.cell(row=row, column=col)
            if fill is not None:
                cell.fill = fill
            if border is not None:
                cell.border = border
            if font is not None:
                cell.font = font
            if align is not None:
                cell.alignment = align
            if number_format is not None:
                cell.number_format = number_format

    def merged(row, col_from, col_to, value=None, *, fill=None, border=None, font=None, align=None, height=None):
        if col_to > col_from:
            sheet.merge_cells(start_row=row, start_column=col_from, end_row=row, end_column=col_to)
        if value is not None:
            sheet.cell(row=row, column=col_from, value=value)
        style_range(row, col_from, col_to, fill=fill, border=border, font=font, align=align)
        if height is not None:
            sheet.row_dimensions[row].height = height

    # ── letterhead: institute block left, document block right ──────────
    logo = _excel_letterhead_image(institution)
    if logo is not None:
        sheet.add_image(logo, "A1")
    scope = " • ".join(
        str(meta.get(key)) for key in ("branch", "head", "account") if meta.get(key)
    )
    period = f"{meta.get('date_from') or 'Beginning'} to {meta.get('date_to') or 'Today'}"
    generated = (
        f"Generated: {tenant_now().strftime('%d/%m/%Y, %I:%M:%S %p')}"
        f" by {meta.get('generated_by') or 'IntelliAttend'}"
    )
    merged(1, 3, 6, _institution_name(institution).upper(),
           font=Font(bold=True, size=16, color=navy),
           align=Alignment(horizontal="left", vertical="center"), height=30)
    merged(1, 7, 9, "LEDGER REPORT", font=Font(bold=True, size=16, color=navy),
           align=Alignment(horizontal="right", vertical="center"))
    merged(2, 3, 6, scope, font=Font(size=9, color=grey),
           align=Alignment(horizontal="left", vertical="center"), height=16)
    merged(2, 7, 9, period, font=Font(size=9, color=grey),
           align=Alignment(horizontal="right", vertical="center"))
    merged(3, 7, 9, generated, font=Font(size=8, color=grey),
           align=Alignment(horizontal="right", vertical="center"), height=16)
    sheet.row_dimensions[4].height = 4
    style_range(4, 1, last_col, fill=PatternFill("solid", fgColor=navy))

    # ── summary boxes ───────────────────────────────────────────────────
    boxes = (
        ("OPENING BALANCE", f"Rs. {_balance_text(float(report.get('opening_balance') or 0), nature)}"),
        ("TOTAL DEBIT", _money(report.get("total_debit"))),
        ("TOTAL CREDIT", _money(report.get("total_credit"))),
        ("CLOSING BALANCE", f"Rs. {_balance_text(float(report.get('closing_balance') or 0), nature)}"),
    )
    for (col_from, col_to), (label, value) in zip(((1, 3), (4, 5), (6, 7), (8, 9)), boxes):
        merged(6, col_from, col_to, label, fill=box_fill, border=box_border,
               font=Font(bold=True, size=8, color=navy),
               align=Alignment(horizontal="left", vertical="center", indent=1), height=18)
        merged(7, col_from, col_to, value, fill=box_fill, border=box_border,
               font=Font(bold=True, size=12, color=navy),
               align=Alignment(horizontal="left", vertical="center", indent=1), height=24)

    # ── table ──────────────────────────────────────────────────────────
    header_row = 9
    for index, (_, label, _) in enumerate(LEDGER_COLUMNS, start=1):
        cell = sheet.cell(row=header_row, column=index, value=label)
        cell.font = Font(bold=True, size=9, color=navy)
        cell.fill = head_fill
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = head_border
    sheet.row_dimensions[header_row].height = 28

    row_index = header_row
    for row in report.get("items") or []:
        row_index += 1
        natural = float(row.get("running_natural") or 0)
        for column_index, (key, _, _) in enumerate(LEDGER_COLUMNS, start=1):
            value = row.get(key)
            number_format = None
            align = Alignment(vertical="center", horizontal="left",
                              wrap_text=key in {"particulars", "narration", "reference_no"})
            if key == "date" and value:
                try:
                    value = date.fromisoformat(str(value)[:10])
                    number_format = "dd-mm-yyyy"
                except ValueError:
                    pass
            elif key in {"debit", "credit"}:
                value = float(value or 0)
                number_format = '#,##0.00;-#,##0.00;"–"'
                align = Alignment(vertical="center", horizontal="right")
            elif key == "running_natural":
                value = f"{abs(natural):,.2f} {_balance_suffix(row.get('nature'), natural)}"
                align = Alignment(vertical="center", horizontal="right")
            cell = sheet.cell(row=row_index, column=column_index, value=value)
            cell.font = Font(size=9)
            cell.alignment = align
            cell.border = row_border
            if number_format:
                cell.number_format = number_format
        sheet.row_dimensions[row_index].height = 24

    # ── footer totals, signatures, powered-by ─────────────────────────
    rule_row = row_index + 1
    sheet.row_dimensions[rule_row].height = 3
    style_range(rule_row, 1, last_col, fill=PatternFill("solid", fgColor=navy))

    footer_row = rule_row + 1
    merged(footer_row, 1, 5,
           f"Closing Balance: Rs. {_balance_text(float(report.get('closing_balance') or 0), nature)}",
           font=Font(bold=True, size=10, color=navy),
           align=Alignment(horizontal="left", vertical="center"), height=20)
    merged(footer_row, 6, 7, f"Debit {_money(report.get('total_debit'))}",
           font=Font(bold=True, size=10, color=navy),
           align=Alignment(horizontal="right", vertical="center"))
    merged(footer_row, 8, 9, f"Credit {_money(report.get('total_credit'))}",
           font=Font(bold=True, size=10, color=navy),
           align=Alignment(horizontal="right", vertical="center"))

    sign_row = footer_row + 3
    line_side = Side(style="thin", color=navy)
    for col_from, col_to in ((1, 4), (6, 9)):
        for col in range(col_from, col_to + 1):
            sheet.cell(row=sign_row, column=col).border = Border(bottom=line_side)
    sheet.row_dimensions[sign_row].height = 22
    label_row = sign_row + 1
    merged(label_row, 1, 4, "Prepared By", font=Font(size=8, color=grey),
           align=Alignment(horizontal="center"))
    merged(label_row, 6, 9, "Authorised Signatory", font=Font(size=8, color=grey),
           align=Alignment(horizontal="center"))

    brand_rule = label_row + 2
    sheet.row_dimensions[brand_rule].height = 2
    for col in range(1, last_col + 1):
        sheet.cell(row=brand_rule, column=col).border = Border(
            bottom=Side(style="thick", color=lime)
        )
    merged(brand_rule + 1, 1, last_col, "powered by  IntelliAttend",
           font=Font(bold=True, size=11, color=teal),
           align=Alignment(horizontal="right", vertical="center"), height=18)

    # ── print setup: A4 landscape, fit width, repeat header ────────────
    sheet.page_setup.orientation = "landscape"
    sheet.page_setup.paperSize = sheet.PAPERSIZE_A4
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    sheet.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
    sheet.print_options.horizontalCentered = True
    sheet.page_margins.left = sheet.page_margins.right = 0.3
    sheet.page_margins.top = 0.4
    sheet.page_margins.bottom = 0.45
    sheet.page_margins.header = sheet.page_margins.footer = 0.2
    sheet.print_title_rows = f"{header_row}:{header_row}"
    sheet.freeze_panes = sheet.cell(row=header_row + 1, column=1)
    sheet.oddFooter.left.text = "IntelliAttend"
    sheet.oddFooter.right.text = "Page &P of &N"

    output = io.BytesIO()
    workbook.save(output)
    return output.getvalue()


def export_ledger_pdf(report: dict[str, Any], institution: Any) -> bytes:
    """A4 landscape printable Ledger Report."""
    pdf = _PdfBuilder(width=842, height=595)
    pdf.new_page()
    meta = report.get("meta") or {}
    nature = meta.get("nature")
    subtitle = (
        f"Branch: {meta.get('branch')}   Head: {meta.get('head')}   Account: {meta.get('account')}   "
        f"{meta.get('date_from') or 'Beginning'} to {meta.get('date_to') or 'Today'}"
    )
    y = _header(pdf, institution, "LEDGER REPORT", subtitle)
    pdf.watermark()
    light_fill = (0.859, 0.914, 0.965)
    box_stroke = NAVY_RGB
    box_w = (pdf.width - 52 - 24) / 4
    boxes = (
        ("OPENING BALANCE", f"Rs. {_balance_text(float(report.get('opening_balance') or 0), nature)}"),
        ("TOTAL DEBIT", _money(report.get("total_debit"))),
        ("TOTAL CREDIT", _money(report.get("total_credit"))),
        ("CLOSING BALANCE", f"Rs. {_balance_text(float(report.get('closing_balance') or 0), nature)}"),
    )
    for index, (label, value) in enumerate(boxes):
        bx = 26 + index * (box_w + 8)
        pdf.rounded_rect(bx, y - 36, box_w, 36, 6, 0.9, light_fill, fill=True, stroke_rgb=box_stroke)
        pdf.text(label, bx + 10, y - 14, 8.5, bold=True, color=NAVY_RGB)
        pdf.text(value, bx + 10, y - 29, 13, bold=True, color=NAVY_RGB)
    y -= 52
    columns = (
        ("Date", 62, "date"),
        ("Voucher No", 74, "voucher_no"),
        ("Type", 66, "transaction_type"),
        ("Reference", 72, "reference_no"),
        ("Particulars", 150, "particulars"),
        ("Debit", 62, "debit"),
        ("Credit", 62, "credit"),
        ("Balance", 74, "balance"),
    )
    def ledger_table_header(current_y: float) -> float:
        total_w = sum(column[1] for column in columns)
        pdf.filled_rect(26, current_y - 22, total_w, 22, light_fill)
        pdf.line(26, current_y, 26 + total_w, current_y, color=NAVY_RGB, width=0.8)
        pdf.line(26, current_y - 22, 26 + total_w, current_y - 22, color=NAVY_RGB, width=0.8)
        x = 26
        for heading, width, _ in columns:
            pdf.text(heading, x + 6, current_y - 15, 7.5, bold=True, color=NAVY_RGB)
            x += width
            if x < 26 + total_w:
                pdf.line(x, current_y - 22, x, current_y, color=(0.75, 0.80, 0.88), width=0.6)
        return current_y - 38

    y = ledger_table_header(y)
    page_no = 1
    for row in report.get("items") or []:
        if y < 70:
            pdf.right_text(f"Page {page_no}", 824, 34, 8)
            pdf.new_page()
            page_no += 1
            y = _header(pdf, institution, "LEDGER REPORT (CONT.)", subtitle)
            pdf.watermark()
            y = ledger_table_header(y)
        balance = (
            f"{abs(float(row.get('running_natural') or 0)):,.2f} "
            f"{_balance_suffix(row.get('nature'), float(row.get('running_natural') or 0))}"
        )
        x = 26
        boundaries: list[float] = []
        for _, width, key in columns:
            if key == "balance":
                value = balance
            elif key in {"debit", "credit"}:
                amount_value = float(row.get(key) or 0)
                value = f"{amount_value:,.2f}" if amount_value else "-"
            else:
                value = _pdf_text(row.get(key))
            bold = key == "balance"
            color = TEAL_RGB if key == "voucher_no" else None
            pdf.text(value[: max(6, int((width - 8) / 4.1))], x + 5, y, 6.6, bold=bold, color=color)
            x += width
            boundaries.append(x)
        for boundary in boundaries[:-1]:
            pdf.line(boundary, y + 4, boundary, y - 11, color=(0.75, 0.80, 0.88), width=0.5)
        pdf.line(26, y - 3, 26 + sum(column[1] for column in columns), y - 3)
        y -= 14
    y -= 4
    pdf.line(26, y, pdf.width - 26, y, color=NAVY_RGB, width=1.0)
    y -= 14
    pdf.text(
        f"Closing Balance: Rs. {_balance_text(float(report.get('closing_balance') or 0), nature)}",
        26, y, 9.5, bold=True,
    )
    pdf.right_text(
        f"Debit {_money(report.get('total_debit'))}  |  Credit {_money(report.get('total_credit'))}",
        pdf.width - 26, y, 9.5, bold=True,
    )
    pdf.line(26, 68, 388, 68)
    pdf.line(428, 68, 790, 68)
    pdf.text("Prepared By", 26, 58, 8)
    pdf.text("Authorised Signatory", 428, 58, 8)
    _powered_by_footer(pdf)
    pdf.right_text(f"Page {page_no}", 824, 48, 8)
    return pdf.build()
