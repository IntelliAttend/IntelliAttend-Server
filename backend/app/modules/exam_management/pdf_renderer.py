"""Server-side official question-paper PDF rendering.

The renderer consumes the same canonical design document stored in
``exam_templates.design_json`` (Phase 5) and the immutable content rows of a
submitted paper version. It reproduces the designer's page geometry, header,
footer and body:

* millimetres drive page size, margins, spacing and logo dimensions;
* points drive typography;
* the header/footer repeat on every printed page via ``@page`` margin
  boxes, which also provide real page numbers (``counter(page)``);
* logos, the page border and header/footer rules are painted as ``@page``
  background layers so they stay anchored to the physical page;
* Chrome prints the resulting HTML/CSS to PDF, so tables, images, page-break
  rules and rich text behave like the browser preview.

KaTeX is executed inside the same headless browser, using the exact KaTeX
runtime/assets the editor uses, so equations match the Phase 6 editor. The
HTML is self-contained (scripts, CSS and fonts are inlined; images are data
URIs) which keeps generation deterministic and offline.

Renderer selection: WeasyPrint was evaluated first, but this environment (and
the slim production image) does not ship Pango/Cairo, and WeasyPrint cannot
execute JavaScript, so KaTeX equations would not match the editor. Headless
Chromium via Playwright is therefore used, documented in the Phase 11 report.
"""

from __future__ import annotations

import asyncio
import base64
import copy
import html
import io
import logging
import re
from datetime import date as _date
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import quote

from app.core.config import settings

logger = logging.getLogger(__name__)

ASSETS_DIR = Path(__file__).resolve().parent / "pdf_assets"
KATEX_DIR = ASSETS_DIR / "katex"
BRANDING_DIR = ASSETS_DIR / "branding"

PAPER_DIMENSIONS: dict[str, tuple[float, float]] = {
    "A4": (210.0, 297.0),
    "A3": (297.0, 420.0),
    "LEGAL": (216.0, 356.0),
}

FONT_CSS: dict[str, str] = {
    "inter": '"Inter", "Roboto", system-ui, sans-serif',
    "roboto": '"Roboto", "Inter", system-ui, sans-serif',
    "segoe": '"Segoe UI", system-ui, sans-serif',
    "arial": '"Arial", "Helvetica", sans-serif',
    "georgia": '"Georgia", "Times New Roman", serif',
    "times": '"Times New Roman", "Times", serif',
    "cambria": '"Cambria", "Georgia", serif',
    "courier": '"Courier New", "Courier", monospace',
}

DEFAULT_MARGINS = {"top": 18.0, "right": 18.0, "bottom": 18.0, "left": 18.0}


class PdfRenderError(Exception):
    """A stable, user-safe rendering failure."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


# ── Small readers ─────────────────────────────────────────────────────


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _num(value: Any, default: float, low: float, high: float) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    if parsed != parsed:  # NaN
        return default
    return max(low, min(high, parsed))


def _bool(value: Any, default: bool) -> bool:
    return value if isinstance(value, bool) else default


def _hex(value: Any, default: str) -> str:
    return value if isinstance(value, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", value) else default


def _one_of(value: Any, allowed: tuple[str, ...], default: str) -> str:
    return value if isinstance(value, str) and value in allowed else default


# Header code slots used to hold a literal subject code ("Code No: R22A6602")
# or a literal regulation badge ("R22"). They now carry tokens so the paper
# binds to the examination setup instead of duplicating values.
_TOKEN_RE = re.compile(r"\{([a-z_]+)\}")
_LEGACY_LEFT_CODE = re.compile(r"^\s*(?:code\s*no\.?|code)\s*:?\s*\S+", re.IGNORECASE)
_LEGACY_RIGHT_CODE = re.compile(r"^\s*[A-Z]{1,4}\d{2}[A-Z0-9]*\s*$")


def _migrate_header_code(text: Any, slot: str) -> Any:
    """Upgrade a legacy literal header code into the matching token."""

    value = text.strip() if isinstance(text, str) else ""
    if not value:
        return text
    if slot == "left" and _LEGACY_LEFT_CODE.match(value):
        return "Code No: {subject_code}"
    if slot == "right" and _LEGACY_RIGHT_CODE.match(value):
        return "{regulation}"
    return text


def _resolve_tokens(text: Any, context: dict[str, str]) -> Any:
    """Replace ``{token}`` placeholders with examination/paper values.

    Unknown tokens (for example the footer's ``{page}``/``{pages}``) are left
    untouched so unrelated templating keeps working.
    """

    if not isinstance(text, str) or "{" not in text:
        return text

    def _replace(match: re.Match[str]) -> str:
        key = match.group(1)
        return context[key] if key in context else match.group(0)

    return _TOKEN_RE.sub(_replace, text)


def _paper_token_context(paper: dict[str, Any]) -> dict[str, str]:
    def text(value: Any) -> str:
        return value.strip() if isinstance(value, str) and value.strip() else ""

    return {
        "subject_code": text(paper.get("subject_code")),
        "subject_name": text(paper.get("subject_name")),
        "regulation": text(paper.get("regulation")),
        "exam_code": text(paper.get("exam_code")),
        "exam_name": text(paper.get("exam_name")),
        "date": _exam_date_label(paper.get("exam_date")),
        "time": text(paper.get("exam_time")),
        "duration": text(paper.get("duration")),
        "max_marks": text(paper.get("max_marks")),
        "course": text(paper.get("course")),
        "paper_code": text(paper.get("paper_code")),
        "title": text(paper.get("title")),
        "academic_year": text(paper.get("academic_year")),
        "semester": text(paper.get("semester")),
        "category": text(paper.get("category")),
        # Phase D: institution-specific tokens. Missing values resolve to "".
        "class": text(paper.get("class")),
        "grade": text(paper.get("grade")),
        "section": text(paper.get("section")),
        "program": text(paper.get("program")),
        "department": text(paper.get("department")),
        "exam_title": text(paper.get("exam_title")),
        "exam_session": text(paper.get("exam_session")),
    }



def _transform(raw: Any, base: dict[str, Any]) -> dict[str, float]:
    """Read the free-positioning offsets the designer applies to an element."""

    record = _as_dict(raw)
    return {
        "offset_x": _num(record.get("offset_x"), base.get("offset_x", 0.0), -400, 400),
        "offset_y": _num(record.get("offset_y"), base.get("offset_y", 0.0), -400, 400),
        "rotation": _num(record.get("rotation"), base.get("rotation", 0.0), -180, 180),
    }



def _font_family(value: Any, default: str = "inter") -> str:
    return value if isinstance(value, str) and value in FONT_CSS else default


def _margins(raw: Any, dims: tuple[float, float]) -> dict[str, float]:
    if isinstance(raw, (int, float, str)):
        side = _num(re.sub(r"[^0-9.\-]", "", str(raw)) or raw, 18.0, 5, 40)
        margins = {"top": side, "right": side, "bottom": side, "left": side}
    else:
        record = _as_dict(raw)
        margins = {
            "top": _num(record.get("top"), DEFAULT_MARGINS["top"], 5, 40),
            "right": _num(record.get("right"), DEFAULT_MARGINS["right"], 5, 40),
            "bottom": _num(record.get("bottom"), DEFAULT_MARGINS["bottom"], 5, 40),
            "left": _num(record.get("left"), DEFAULT_MARGINS["left"], 5, 40),
        }
    width, height = dims
    max_h = max(5.0, (width - 60) / 2)
    max_v = max(5.0, (height - 80) / 2)
    margins["left"] = min(margins["left"], max_h)
    margins["right"] = min(margins["right"], max_h)
    margins["top"] = min(margins["top"], max_v)
    margins["bottom"] = min(margins["bottom"], max_v)
    return margins


def _text_block(raw: Any, base: dict[str, Any]) -> dict[str, Any]:
    record = _as_dict(raw)
    return {
        "enabled": _bool(record.get("enabled"), base["enabled"]),
        "font_family": _font_family(record.get("font_family"), base["font_family"]),
        "font_size": _num(record.get("font_size"), base["font_size"], 6, 32),
        "font_weight": _num(record.get("font_weight"), base["font_weight"], 100, 900),
        "italic": _bool(record.get("italic"), base.get("italic", False)),
        "underline": _bool(record.get("underline"), base.get("underline", False)),
        "text_align": _one_of(
            record.get("text_align"), ("left", "center", "right", "justify"), base["text_align"]
        ),
        "line_height": _num(record.get("line_height"), base["line_height"], 0.8, 3),
        "letter_spacing": _num(
            record.get("letter_spacing"), base["letter_spacing"], -1, 4
        ),
        "color": _hex(record.get("color"), base["color"]),
        "margin_top": _num(record.get("margin_top"), base["margin_top"], 0, 12),
        "margin_bottom": _num(record.get("margin_bottom"), base["margin_bottom"], 0, 12),
        **_transform(record, base),
    }


def _border(raw: Any, base: dict[str, Any], *, enabled: bool | None = None) -> dict[str, Any]:
    record = _as_dict(raw)
    out = {
        "width": _num(record.get("width"), base["width"], 0, 4),
        "style": _one_of(
            record.get("style"), ("solid", "dashed", "dotted", "double", "none"), base["style"]
        ),
        "color": _hex(record.get("color"), base["color"]),
    }
    if enabled is not None:
        out["enabled"] = _bool(record.get("enabled"), enabled)
    return out


def _default_design() -> dict[str, Any]:
    return {
        "meta": {
            "name": "",
            "description": "",
            "audience": "",
            "level": "",
            "language": "en",
            "tags": [],
        },
        "page": {
            "size": "A4",
            "orientation": "portrait",
            "margins": dict(DEFAULT_MARGINS),
            "background": "#ffffff",
            "border": {
                "enabled": False,
                "inset": 4.0,
                "width": 0.5,
                "style": "solid",
                "color": "#cbd5e1",
            },
            "print_sides": "single",
        },
        "header": {
            "enabled": True,
            "height": 30.0,
            "gap": 10.0,
            "vertical_align": "center",
            "logos_enabled": True,
            "left_logo": {
                "enabled": True,
                "artifact_id": None,
                "width": 20.0,
                "height": 20.0,
                "align": "left",
                "valign": "center",
                "fit": "contain",
                "radius": 0.0,
                "border": {"width": 0.0, "style": "solid", "color": "#cbd5e1"},
            },
            "left_text": {
                "enabled": False,
                "font_family": "inter",
                "font_size": 10.0,
                "font_weight": 700.0,
                "text_align": "left",
                "line_height": 1.35,
                "letter_spacing": 0.0,
                "color": "#0f172a",
                "margin_top": 0.0,
                "margin_bottom": 0.0,
                "text": "",
                "boxed": False,
            },
            "institution": {
                "enabled": True,
                "font_family": "inter",
                "font_size": 15.0,
                "font_weight": 700.0,
                "text_align": "center",
                "line_height": 1.25,
                "letter_spacing": 0.0,
                "color": "#0f172a",
                "margin_top": 0.0,
                "margin_bottom": 0.0,
                "name": "Institution",
                "details": "",
                "details_font_size": 10.0,
                "details_font_weight": 400.0,
                "details_color": "",
            },
            "right_text": {
                "enabled": False,
                "font_family": "inter",
                "font_size": 11.0,
                "font_weight": 700.0,
                "text_align": "right",
                "line_height": 1.35,
                "letter_spacing": 0.0,
                "color": "#0f172a",
                "margin_top": 0.0,
                "margin_bottom": 0.0,
                "text": "",
                "boxed": True,
            },
            "right_logo": {
                "enabled": True,
                "artifact_id": None,
                "width": 22.0,
                "height": 16.0,
                "align": "right",
                "valign": "center",
                "fit": "contain",
                "radius": 0.0,
                "border": {"width": 0.0, "style": "solid", "color": "#cbd5e1"},
            },
            "roll_no": {
                "enabled": False,
                "label": "Roll No",
                "boxes": 10,
                "box_width": 8.0,
                "box_height": 6.0,
                "rows": 1,
                "columns": 10,
                "show_index": False,
                "box_style": "box",
            },
            "rows": [],
            "separator": {
                "enabled": True,
                "width": 0.75,
                "style": "solid",
                "color": "#0f172a",
                "spacing": 3.0,
            },
        },
        "footer": {
            "enabled": True,
            "height": 16.0,
            "gap": 8.0,
            "left_text": {
                "enabled": True,
                "font_family": "inter",
                "font_size": 9.0,
                "font_weight": 400.0,
                "text_align": "left",
                "line_height": 1.35,
                "letter_spacing": 0.0,
                "color": "#475569",
                "margin_top": 0.0,
                "margin_bottom": 0.0,
                "text": "",
            },
            "center_text": {
                "enabled": True,
                "font_family": "inter",
                "font_size": 9.0,
                "font_weight": 400.0,
                "text_align": "center",
                "line_height": 1.35,
                "letter_spacing": 0.0,
                "color": "#475569",
                "margin_top": 0.0,
                "margin_bottom": 0.0,
                "text": "",
            },
            "right_text": {
                "enabled": True,
                "font_family": "inter",
                "font_size": 9.0,
                "font_weight": 400.0,
                "text_align": "right",
                "line_height": 1.35,
                "letter_spacing": 0.0,
                "color": "#475569",
                "margin_top": 0.0,
                "margin_bottom": 0.0,
                "text": "",
            },
            "page_number": {
                "enabled": True,
                "font_family": "inter",
                "font_size": 9.0,
                "font_weight": 400.0,
                "text_align": "right",
                "line_height": 1.35,
                "letter_spacing": 0.0,
                "color": "#475569",
                "margin_top": 0.0,
                "margin_bottom": 0.0,
                "format": "Page {page} of {pages}",
            },
            "separator": {
                "enabled": True,
                "width": 0.5,
                "style": "solid",
                "color": "#94a3b8",
                "spacing": 2.0,
            },
        },
        "body": {
            "font_family": "inter",
            "font_size": 11.0,
            "font_weight": 400.0,
            "text_align": "left",
            "line_height": 1.6,
            "letter_spacing": 0.0,
            "element_spacing": 6.0,
            "color": "#0f172a",
            "layout": "flow",
            "choice_numbering": "shared",
            "question_gap_mm": 3.0,
            "keep_blocks_together": False,
            "outcome_columns": {"bcll": False, "co": False, "marks": False},
        },
        "exam": {
            "enabled": True,
            "date": "",
            "time": "",
            "subject_name": "",
            "subject_code": "",
            "course": "",
            "duration": "",
            "max_marks": "",
            "layout": "inline",
            "extra_rows": [],
        },
    }


def _meta(raw: Any, base: dict[str, Any]) -> dict[str, Any]:
    record = _as_dict(raw)
    raw_tags = record.get("tags")
    if isinstance(raw_tags, list):
        tags: list[str] = []
        for item in raw_tags[:20]:
            if isinstance(item, str) and item.strip():
                tags.append(item.strip()[:40])
    else:
        tags = list(base.get("tags") or [])
    return {
        "name": str(record.get("name") or base.get("name") or "")[:120],
        "description": str(record.get("description") or base.get("description") or "")[:500],
        "audience": _one_of(record.get("audience"), ("", "school", "college"), ""),
        "level": str(record.get("level") or base.get("level") or "")[:40],
        "language": str(record.get("language") or base.get("language") or "en")[:20],
        "tags": tags,
    }


def _header_rows(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, item in enumerate(raw[:8]):
        record = _as_dict(item)
        row_id = str(record.get("id") or f"header-row-{index + 1}")[:64]
        while row_id in seen:
            row_id = f"{row_id}-{index + 1}"
        seen.add(row_id)
        rows.append(
            {
                "id": row_id,
                "left": str(record.get("left") or "")[:200],
                "center": str(record.get("center") or "")[:200],
                "right": str(record.get("right") or "")[:200],
                "font_size": _num(record.get("font_size"), 10, 6, 24),
                "visible": _bool(record.get("visible"), True),
            }
        )
    return rows


def _exam_extra_rows(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, item in enumerate(raw[:12]):
        record = _as_dict(item)
        row_id = str(record.get("id") or f"exam-row-{index + 1}")[:64]
        while row_id in seen:
            row_id = f"{row_id}-{index + 1}"
        seen.add(row_id)
        rows.append(
            {
                "id": row_id,
                "label": str(record.get("label") or "")[:60],
                "value": str(record.get("value") or "")[:200],
                "visible": _bool(record.get("visible"), True),
            }
        )
    return rows


def _exam(raw: Any, base: dict[str, Any]) -> dict[str, Any]:
    record = _as_dict(raw)

    def _text(key: str, max_length: int = 160) -> str:
        value = record.get(key)
        return value[:max_length] if isinstance(value, str) else base.get(key, "")

    return {
        "enabled": _bool(record.get("enabled"), base["enabled"]),
        "date": _text("date", 40),
        "time": _text("time", 40),
        "subject_name": _text("subject_name", 160),
        "subject_code": _text("subject_code", 40),
        "course": _text("course", 120),
        "duration": _text("duration", 40),
        "max_marks": _text("max_marks", 40),
        "layout": _one_of(record.get("layout"), ("inline", "stacked"), "inline"),
        "extra_rows": _exam_extra_rows(record.get("extra_rows")),
        **_transform(record, base),
    }


def _logo(raw: Any, base: dict[str, Any], max_w: float, max_h: float) -> dict[str, Any]:
    # A legacy document may store a bare boolean for the logo slot.
    if isinstance(raw, bool):
        return {**base, "enabled": raw}
    record = _as_dict(raw)
    artifact = record.get("artifact_id")
    return {
        "enabled": _bool(record.get("enabled"), base["enabled"]),
        "artifact_id": artifact if isinstance(artifact, str) and artifact else None,
        "width": _num(record.get("width"), base["width"], 5, max(5, max_w)),
        "height": _num(record.get("height"), base["height"], 5, max(5, max_h)),
        "align": _one_of(record.get("align"), ("left", "center", "right"), base["align"]),
        "valign": _one_of(
            record.get("valign"), ("top", "center", "bottom"), base["valign"]
        ),
        "fit": _one_of(record.get("fit"), ("contain", "cover"), base["fit"]),
        "radius": _num(record.get("radius"), base["radius"], 0, 12),
        "border": _border(record.get("border"), base["border"]),
        **_transform(record, base),
    }


def _section_text_style(raw: Any, base: dict[str, Any]) -> dict[str, Any]:
    record = _as_dict(raw)
    return {
        "font_family": _font_family(record.get("font_family"), base["font_family"]),
        "font_size": _num(record.get("font_size"), base["font_size"], 6, 32),
        "font_weight": _num(record.get("font_weight"), base["font_weight"], 100, 900),
        "italic": _bool(record.get("italic"), base["italic"]),
        "underline": _bool(record.get("underline"), base["underline"]),
        "color": _hex(record.get("color"), base["color"]),
        "text_align": _one_of(
            record.get("text_align"),
            ("left", "center", "right", "justify"),
            base["text_align"],
        ),
        **_transform(record, base),
    }


def _canvas_element(raw: Any, index: int) -> dict[str, Any]:
    record = _as_dict(raw)
    element_type = _one_of(
        record.get("type"), ("text", "line", "rectangle", "ellipse", "image"), "text"
    )
    artifact = record.get("artifact_id")
    return {
        "id": str(record.get("id") or f"element-{index + 1}")[:64],
        "type": element_type,
        "page": _one_of(record.get("page"), ("first", "all"), "all"),
        "x": _num(record.get("x"), 0, -200, 400),
        "y": _num(record.get("y"), 0, -200, 600),
        "width": _num(record.get("width"), 40, 1, 400),
        "height": _num(record.get("height"), 0 if element_type == "line" else 12, 0, 400),
        "rotation": _num(record.get("rotation"), 0, -180, 180),
        "z": int(_num(record.get("z"), index, -50, 500)),
        "text": str(record.get("text") or "")[:500],
        "font_family": _font_family(record.get("font_family"), "inter"),
        "font_size": _num(record.get("font_size"), 10, 6, 32),
        "font_weight": _num(record.get("font_weight"), 400, 100, 900),
        "italic": _bool(record.get("italic"), False),
        "underline": _bool(record.get("underline"), False),
        "text_align": _one_of(
            record.get("text_align"), ("left", "center", "right", "justify"), "left"
        ),
        "line_height": _num(record.get("line_height"), 1.35, 0.9, 3),
        "letter_spacing": _num(record.get("letter_spacing"), 0, -1, 4),
        "color": _hex(record.get("color"), "#0f172a"),
        "fill": _hex(record.get("fill"), "#ffffff"),
        "fill_opacity": _num(record.get("fill_opacity"), 0, 0, 1),
        "border": _border(
            record.get("border"), {"width": 0.5, "style": "solid", "color": "#94a3b8"}
        ),
        "radius": _num(record.get("radius"), 0, 0, 40),
        "fit": _one_of(record.get("fit"), ("contain", "cover"), "contain"),
        "artifact_id": artifact if isinstance(artifact, str) and artifact else None,
    }


def normalise_design(raw: Any) -> dict[str, Any]:
    """Upgrade/validate a stored design into the canonical renderer shape.

    The frontend already normalises documents before saving; this is the
    server-side safety net for legacy/system templates and for direct DB edits.
    """

    base = _default_design()
    doc = _as_dict(raw)
    page = _as_dict(doc.get("page"))
    size = _one_of(str(page.get("size", "A4")).upper(), ("A4", "A3", "LEGAL"), "A4")
    orientation = _one_of(
        page.get("orientation"), ("portrait", "landscape"), "portrait"
    )
    dims = PAPER_DIMENSIONS[size]
    if orientation == "landscape":
        dims = (dims[1], dims[0])

    margins = _margins(page.get("margins"), dims)
    header_raw = _as_dict(doc.get("header"))
    footer_raw = _as_dict(doc.get("footer"))
    max_header = min(80.0, dims[1] * 0.3)
    max_footer = min(60.0, dims[1] * 0.18)
    header_height = _num(header_raw.get("height"), base["header"]["height"], 12, max_header)
    footer_height = _num(footer_raw.get("height"), base["footer"]["height"], 8, max_footer)
    available = dims[1] - margins["top"] - margins["bottom"] - 30
    if header_height + footer_height > available > 0:
        scale = available / (header_height + footer_height)
        header_height = max(12.0, header_height * scale)
        footer_height = max(8.0, footer_height * scale)

    content_width = dims[0] - margins["left"] - margins["right"]
    max_logo_w = max(8.0, min(60.0, content_width * 0.32))
    max_logo_h = max(6.0, header_height - 4)

    legacy_left = _bool(header_raw.get("logo_left"), True)
    legacy_institution = _bool(header_raw.get("institution_center"), True)
    legacy_right = _bool(header_raw.get("logo_right"), True)

    left_logo = _logo(
        header_raw.get("left_logo"),
        {**base["header"]["left_logo"], "enabled": legacy_left},
        max_logo_w,
        max_logo_h,
    )
    right_logo = _logo(
        header_raw.get("right_logo"),
        {**base["header"]["right_logo"], "enabled": legacy_right},
        max_logo_w,
        max_logo_h,
    )

    inst_raw = _as_dict(header_raw.get("institution"))
    institution = {
        **_text_block(
            inst_raw,
            {**base["header"]["institution"], "enabled": legacy_institution},
        ),
        "name": str(inst_raw.get("name") or base["header"]["institution"]["name"]),
        "details": str(
            inst_raw.get("details")
            if isinstance(inst_raw.get("details"), str)
            else base["header"]["institution"]["details"]
        ),
        "details_font_size": _num(
            inst_raw.get("details_font_size"),
            base["header"]["institution"]["details_font_size"],
            0,
            40,
        ),
        "details_font_weight": _num(
            inst_raw.get("details_font_weight"),
            base["header"]["institution"]["details_font_weight"],
            100,
            900,
        ),
        "details_color": _hex(
            inst_raw.get("details_color"), base["header"]["institution"]["details_color"]
        )
        if isinstance(inst_raw.get("details_color"), str)
        and inst_raw.get("details_color")
        else "",
    }

    def header_text(name: str) -> dict[str, Any]:
        slot = "left" if name == "left_text" else "right"
        raw_value = header_raw.get(name)
        if isinstance(raw_value, str):
            block = _text_block({}, base["header"][name])
            block["text"] = raw_value
            block["enabled"] = bool(raw_value.strip())
            block["boxed"] = base["header"][name]["boxed"]
            block["text"] = _migrate_header_code(block["text"], slot)
            return block
        record = _as_dict(raw_value)
        block = _text_block(record, base["header"][name])
        block["text"] = str(record.get("text") or base["header"][name]["text"])
        block["boxed"] = _bool(record.get("boxed"), base["header"][name]["boxed"])
        block["text"] = _migrate_header_code(block["text"], slot)
        return block

    roll_no_raw = _as_dict(header_raw.get("roll_no"))
    roll_no = {
        "enabled": _bool(roll_no_raw.get("enabled"), base["header"]["roll_no"]["enabled"]),
        "label": str(roll_no_raw.get("label") or base["header"]["roll_no"]["label"])[:40],
        "boxes": int(_num(roll_no_raw.get("boxes"), base["header"]["roll_no"]["boxes"], 0, 20)),
        "box_width": _num(
            roll_no_raw.get("box_width"), base["header"]["roll_no"]["box_width"], 2, 20
        ),
        "box_height": _num(
            roll_no_raw.get("box_height"), base["header"]["roll_no"]["box_height"], 2, 20
        ),
        "rows": int(_num(roll_no_raw.get("rows"), 1, 1, 10)),
        "columns": int(_num(roll_no_raw.get("columns"), 10, 0, 20)),
        "show_index": _bool(roll_no_raw.get("show_index"), False),
        "box_style": _one_of(roll_no_raw.get("box_style"), ("box", "underline"), "box"),
    }

    header_sep_raw = header_raw.get("separator")
    if isinstance(header_sep_raw, bool):
        header_sep_raw = {"enabled": header_sep_raw}
    header_separator = {
        **_border(header_sep_raw, base["header"]["separator"]),
        "enabled": _bool(
            _as_dict(header_sep_raw).get("enabled"), base["header"]["separator"]["enabled"]
        ),
        "spacing": _num(
            _as_dict(header_sep_raw).get("spacing"), base["header"]["separator"]["spacing"], 0, 12
        ),
    }

    def footer_text(name: str) -> dict[str, Any]:
        raw_value = footer_raw.get(name)
        if isinstance(raw_value, str):
            block = _text_block({}, base["footer"][name])
            block["text"] = raw_value
            block["enabled"] = bool(raw_value.strip())
            return block
        record = _as_dict(raw_value)
        block = _text_block(record, base["footer"][name])
        block["text"] = str(record.get("text") or base["footer"][name]["text"])
        return block

    page_number_raw = footer_raw.get("page_number")
    if isinstance(page_number_raw, bool):
        page_number_raw = {"enabled": page_number_raw}
    elif isinstance(page_number_raw, str):
        page_number_raw = {"enabled": True, "format": page_number_raw}
    page_number = {
        **_text_block(page_number_raw, base["footer"]["page_number"]),
        "format": str(
            _as_dict(page_number_raw).get("format") or base["footer"]["page_number"]["format"]
        ),
    }

    footer_sep_raw = footer_raw.get("separator")
    if isinstance(footer_sep_raw, bool):
        footer_sep_raw = {"enabled": footer_sep_raw}
    footer_separator = {
        **_border(footer_sep_raw, base["footer"]["separator"]),
        "enabled": _bool(
            _as_dict(footer_sep_raw).get("enabled"), base["footer"]["separator"]["enabled"]
        ),
        "spacing": _num(
            _as_dict(footer_sep_raw).get("spacing"), base["footer"]["separator"]["spacing"], 0, 12
        ),
    }

    body_raw = _as_dict(doc.get("body"))
    outcome_raw = _as_dict(body_raw.get("outcome_columns"))
    body = {
        "font_family": _font_family(body_raw.get("font_family"), base["body"]["font_family"]),
        "font_size": _num(body_raw.get("font_size"), base["body"]["font_size"], 6, 24),
        "font_weight": _num(
            body_raw.get("font_weight"), base["body"]["font_weight"], 100, 900
        ),
        "text_align": _one_of(
            body_raw.get("text_align"),
            ("left", "center", "right", "justify"),
            base["body"]["text_align"],
        ),
        "line_height": _num(
            body_raw.get("line_height"), base["body"]["line_height"], 0.9, 3
        ),
        "letter_spacing": _num(
            body_raw.get("letter_spacing"), base["body"]["letter_spacing"], -1, 4
        ),
        "element_spacing": _num(
            body_raw.get("element_spacing"), base["body"]["element_spacing"], 0, 20
        ),
        "color": _hex(body_raw.get("color"), base["body"]["color"]),
        "layout": _one_of(body_raw.get("layout"), ("flow", "tabular"), "flow"),
        "choice_numbering": _one_of(
            body_raw.get("choice_numbering"), ("shared", "sequential"), "shared"
        ),
        "question_gap_mm": _num(body_raw.get("question_gap_mm"), 3, 0, 40),
        "keep_blocks_together": _bool(body_raw.get("keep_blocks_together"), False),
        "outcome_columns": {
            "bcll": _bool(outcome_raw.get("bcll"), False),
            "co": _bool(outcome_raw.get("co"), False),
            "marks": _bool(outcome_raw.get("marks"), False),
        },
    }

    page_border_raw = _as_dict(page.get("border"))
    page_border = {
        **_border(page_border_raw, base["page"]["border"]),
        "enabled": _bool(page_border_raw.get("enabled"), base["page"]["border"]["enabled"]),
        "inset": _num(page_border_raw.get("inset"), base["page"]["border"]["inset"], 0, 20),
    }

    title_style_base = {
        "font_family": body["font_family"],
        "font_size": min(24.0, body["font_size"] + 1),
        "font_weight": 700.0,
        "italic": False,
        "underline": False,
        "color": body["color"],
        "text_align": "center",
    }
    instructions_style_base = {
        "font_family": body["font_family"],
        "font_size": max(6.0, body["font_size"] * 0.86),
        "font_weight": body["font_weight"],
        "italic": True,
        "underline": False,
        "color": body["color"],
        "text_align": "center" if body["layout"] == "tabular" else "left",
    }
    sections: list[dict[str, Any]] = []
    sections_raw = doc.get("sections")
    if isinstance(sections_raw, list):
        for index, item in enumerate(sections_raw[:12]):
            record = _as_dict(item)
            sections.append(
                {
                    "id": str(record.get("id") or f"section-{index + 1}")[:64],
                    "title": str(record.get("title") or "")[:80],
                    "instructions": str(record.get("instructions") or "")[:400],
                    "marks_display": _bool(record.get("marks_display"), True),
                    "marks_per_question": _num(
                        record.get("marks_per_question"), 5, 0, 100
                    ),
                    "questions": int(_num(record.get("questions"), 0, 0, 40)),
                    "marks_label": str(record.get("marks_label") or "Marks")[:40],
                    "marks_alignment": _one_of(
                        record.get("marks_alignment"), ("left", "center", "right"), "right"
                    ),
                    "keep_together": _bool(record.get("keep_together"), False),
                    "title_style": _section_text_style(
                        record.get("title_style"), title_style_base
                    ),
                    "instructions_style": _section_text_style(
                        record.get("instructions_style"), instructions_style_base
                    ),
                }
            )

    elements: list[dict[str, Any]] = []
    elements_raw = doc.get("elements")
    if isinstance(elements_raw, list):
        for index, item in enumerate(elements_raw[:80]):
            elements.append(_canvas_element(item, index))

    return {
        "meta": _meta(doc.get("meta"), base["meta"]),
        "page": {
            "size": size,
            "orientation": orientation,
            "margins": margins,
            "background": _hex(page.get("background"), base["page"]["background"]),
            "border": page_border,
            "print_sides": _one_of(
                page.get("print_sides"), ("single", "double"), base["page"]["print_sides"]
            ),
        },
        "header": {
            "enabled": _bool(header_raw.get("enabled"), base["header"]["enabled"]),
            "height": header_height,
            "gap": _num(header_raw.get("gap"), base["header"]["gap"], 0, 30),
            "vertical_align": _one_of(
                header_raw.get("vertical_align"),
                ("top", "center", "bottom"),
                base["header"]["vertical_align"],
            ),
            "logos_enabled": _bool(
                header_raw.get("logos_enabled"), base["header"]["logos_enabled"]
            ),
            "left_logo": left_logo,
            "left_text": header_text("left_text"),
            "institution": institution,
            "right_text": header_text("right_text"),
            "right_logo": right_logo,
            "roll_no": roll_no,
            "rows": _header_rows(header_raw.get("rows")),
            "separator": header_separator,
            **_transform(header_raw, base["header"]),
        },
        "footer": {
            "enabled": _bool(footer_raw.get("enabled"), base["footer"]["enabled"]),
            "height": footer_height,
            "gap": _num(footer_raw.get("gap"), base["footer"]["gap"], 0, 20),
            "left_text": footer_text("left_text"),
            "center_text": footer_text("center_text"),
            "right_text": footer_text("right_text"),
            "page_number": page_number,
            "separator": footer_separator,
            **_transform(footer_raw, base["footer"]),
        },
        "body": body,
        "exam": _exam(doc.get("exam"), base["exam"]),
        "sections": sections,
        "elements": elements,
    }


# ── KaTeX assets (inlined once) ──────────────────────────────────────


@lru_cache(maxsize=1)
def _katex_assets() -> tuple[str, str]:
    try:
        js = (KATEX_DIR / "katex.min.js").read_text(encoding="utf-8")
        css = (KATEX_DIR / "katex.min.css").read_text(encoding="utf-8")
    except OSError as exc:  # pragma: no cover - deployment guard
        raise PdfRenderError(
            "PDF_ASSETS_MISSING", "KaTeX rendering assets are not installed"
        ) from exc

    # Keep only woff2 (the editor's default) and inline each font so the HTML is
    # self-contained; relative file URLs do not resolve inside set_content().
    css = re.sub(r',url\(fonts/[^)]+\.woff\)\s*format\("woff"\)', "", css)
    css = re.sub(r',url\(fonts/[^)]+\.ttf\)\s*format\("truetype"\)', "", css)

    def _font(match: re.Match[str]) -> str:
        name = match.group(1)
        try:
            data = (KATEX_DIR / "fonts" / name).read_bytes()
        except OSError:
            return match.group(0)
        encoded = base64.b64encode(data).decode("ascii")
        return f'url(data:font/woff2;base64,{encoded}) format("woff2")'

    css = re.sub(r"url\(fonts/([^)]+\.woff2)\)", _font, css)
    return js, css


# ── Content rendering ────────────────────────────────────────────────


def _escape(value: Any) -> str:
    return html.escape(str(value if value is not None else ""), quote=True)


def _safe_href(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    if re.match(r"^(https?:|mailto:)", value, re.IGNORECASE):
        return value
    return None


def _render_marks(node: dict[str, Any], inner: str) -> str:
    out = inner
    for mark in node.get("marks") or []:
        if not isinstance(mark, dict):
            continue
        kind = mark.get("type")
        if kind == "bold":
            out = f"<strong>{out}</strong>"
        elif kind == "italic":
            out = f"<em>{out}</em>"
        elif kind == "underline":
            out = f'<span style="text-decoration:underline">{out}</span>'
        elif kind == "strike":
            out = f'<span style="text-decoration:line-through">{out}</span>'
        elif kind == "superscript":
            out = f"<sup>{out}</sup>"
        elif kind == "subscript":
            out = f"<sub>{out}</sub>"
        elif kind == "link":
            href = _safe_href((mark.get("attrs") or {}).get("href"))
            if href:
                out = f'<a href="{_escape(href)}">{out}</a>'
    return out


def _render_table_cell(node: dict[str, Any], src_map: dict[str, str]) -> str:
    attrs = node.get("attrs") or {}
    tag = "th" if node.get("type") == "tableHeader" else "td"
    span = ""
    colspan = attrs.get("colspan")
    rowspan = attrs.get("rowspan")
    if isinstance(colspan, int) and colspan > 1:
        span += f' colspan="{colspan}"'
    if isinstance(rowspan, int) and rowspan > 1:
        span += f' rowspan="{rowspan}"'
    inner = "".join(_render_node(child, src_map) for child in node.get("content") or [])
    return f"<{tag}{span}>{inner}</{tag}>"


def _render_image(node: dict[str, Any], src_map: dict[str, str]) -> str:
    attrs = node.get("attrs") or {}
    original = attrs.get("src")
    artifact_id = attrs.get("artifact_id")
    src = None
    if isinstance(original, str) and original:
        src = src_map.get(original)
    if not src and isinstance(artifact_id, str) and artifact_id:
        src = src_map.get(artifact_id)
    alt = _escape(attrs.get("alt") or "")
    if not src:
        # Never let a missing image break the page; show a small placeholder.
        return f'<span class="image-missing">[image{": " + alt if alt else ""}]</span>'
    width = attrs.get("width_mm")
    style = ""
    if isinstance(width, (int, float)) and width > 0:
        style = f' style="width:{_mm(float(width))}mm"'
    return f'<img class="paper-image" src="{src}" alt="{alt}"{style}>'


def _list_of_dicts(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, dict)]


def _item_text(item: dict[str, Any]) -> str:
    text = item.get("text")
    if isinstance(text, str) and text.strip():
        return _escape(text.strip())
    caption = item.get("caption")
    if isinstance(caption, str) and caption.strip():
        return _escape(caption.strip())
    if item.get("artifact_id"):
        return '<span class="ia-picture-missing-inline">[picture]</span>'
    return "&mdash;"


def _render_blank(attrs: dict[str, Any]) -> str:
    style = attrs.get("style")
    style = style if style in ("dots", "line", "box") else "dots"
    width = _num(attrs.get("width_mm"), 30, 5, 120)
    hint = attrs.get("hint")
    inner = _escape(hint) if isinstance(hint, str) and hint.strip() else "&nbsp;"
    return (
        f'<span class="ia-blank ia-blank-{style}" '
        f'style="min-width:{_mm(width)}mm">{inner}</span>'
    )


def _render_matching(attrs: dict[str, Any]) -> str:
    left = _list_of_dicts(attrs.get("left"))
    right = _list_of_dicts(attrs.get("right"))
    rows = max(len(left), len(right))
    if rows == 0:
        return ""
    left_heading = _escape(str(attrs.get("left_heading") or "Column A"))
    right_heading = _escape(str(attrs.get("right_heading") or "Column B"))
    show_letters = attrs.get("show_letters") is not False
    body: list[str] = []
    for index in range(rows):
        left_text = _item_text(left[index]) if index < len(left) else "&mdash;"
        right_text = _item_text(right[index]) if index < len(right) else "&mdash;"
        letter = (
            f'<span class="ia-match-letter">({chr(ord("a") + (index % 26))})</span> '
            if show_letters
            else ""
        )
        body.append(
            "<tr>"
            f'<td class="ia-match-left">{left_text}</td>'
            '<td class="ia-match-answer"></td>'
            f'<td class="ia-match-right">{letter}{right_text}</td>'
            "</tr>"
        )
    return (
        '<table class="ia-matching"><thead><tr>'
        f'<th class="ia-match-left">{left_heading}</th>'
        '<th class="ia-match-answer"></th>'
        f'<th class="ia-match-right">{right_heading}</th>'
        "</tr></thead><tbody>"
        + "".join(body)
        + "</tbody></table>"
    )


def _render_ordering(attrs: dict[str, Any]) -> str:
    items = _list_of_dicts(attrs.get("items"))
    if not items:
        return ""
    rows = "".join(
        '<div class="ia-order-item">'
        '<span class="ia-order-box"></span>'
        f'<span class="ia-order-text">{_item_text(item)}</span>'
        "</div>"
        for item in items
    )
    return f'<div class="ia-ordering">{rows}</div>'


def _render_picture_grid(attrs: dict[str, Any], src_map: dict[str, str]) -> str:
    items = _list_of_dicts(attrs.get("items"))
    if not items:
        return ""
    columns = int(_num(attrs.get("columns"), 3, 1, 6))
    height = _num(attrs.get("item_height_mm"), 28, 10, 80)
    cells: list[str] = []
    for item in items:
        artifact_id = item.get("artifact_id")
        src = src_map.get(str(artifact_id)) if artifact_id else None
        if src:
            media = (
                f'<img class="ia-picture-image" src="{_escape(src)}"'
                f' style="max-height:{_mm(max(8.0, height - 8))}mm" alt="">'
            )
        else:
            media = '<div class="ia-picture-missing">[picture]</div>'
        caption = item.get("caption")
        caption_html = (
            f'<figcaption class="ia-picture-caption">{_escape(str(caption))}</figcaption>'
            if isinstance(caption, str) and caption.strip()
            else ""
        )
        cells.append(
            f'<figure class="ia-picture-item" style="min-height:{_mm(height)}mm">'
            f"{media}{caption_html}</figure>"
        )
    return (
        f'<div class="ia-picture-grid" '
        f'style="grid-template-columns:repeat({columns},minmax(0,1fr))">'
        + "".join(cells)
        + "</div>"
    )


def _render_label_diagram(attrs: dict[str, Any], src_map: dict[str, str]) -> str:
    labels = _list_of_dicts(attrs.get("labels"))
    artifact_id = attrs.get("artifact_id")
    src = src_map.get(str(artifact_id)) if artifact_id else None
    if src:
        media = f'<img class="ia-label-image" src="{_escape(src)}" alt="">'
    else:
        media = '<div class="ia-label-missing">[diagram]</div>'
    markers: list[str] = []
    for index, label in enumerate(labels):
        x = _num(label.get("x"), 0, 0, 100)
        y = _num(label.get("y"), 0, 0, 100)
        markers.append(
            f'<span class="ia-label-marker" style="left:{x}%;top:{y}%">'
            f"{index + 1}</span>"
        )
    bank = ""
    if attrs.get("show_bank") is not False and labels:
        entries = "".join(
            f'<span class="ia-label-bank-item">{index + 1}. '
            f"{_escape(str(label.get('text') or '—'))}</span>"
            for index, label in enumerate(labels)
        )
        bank = f'<div class="ia-label-bank">{entries}</div>'
    return (
        '<div class="ia-label-diagram">'
        f'<div class="ia-label-canvas">{media}{"".join(markers)}</div>'
        f"{bank}</div>"
    )


def _render_answer_lines(attrs: dict[str, Any]) -> str:
    lines = attrs.get("lines", 0)
    spacing = attrs.get("spacing_mm", 8)
    try:
        count = max(0, min(30, int(lines)))
        gap = max(2.0, min(20.0, float(spacing)))
    except (TypeError, ValueError):
        count, gap = 0, 8.0
    ruled = attrs.get("ruled") is not False
    label = attrs.get("label")
    label_html = (
        f'<span class="ia-answer-label">{_escape(str(label))}</span>'
        if isinstance(label, str) and label.strip()
        else ""
    )
    klass = "ia-answer-lines" + ("" if ruled else " ia-answer-lines-unruled")
    rules = "".join('<div class="answer-line"></div>' for _ in range(count))
    return (
        f'<div class="{klass}" style="--answer-line-gap:{_mm(gap)}mm">'
        f"{label_html}{rules}</div>"
    )


def _render_answer_box(attrs: dict[str, Any]) -> str:
    height = _num(attrs.get("height_mm"), 40, 10, 200)
    guide = attrs.get("guide")
    guide = guide if guide in ("none", "grid", "dots") else "none"
    border = attrs.get("border") is not False
    label = attrs.get("label")
    label_html = (
        f'<span class="ia-answer-label">{_escape(str(label))}</span>'
        if isinstance(label, str) and label.strip()
        else ""
    )
    style = f"min-height:{_mm(height)}mm;"
    if not border:
        style += "border:none;"
    if guide == "grid":
        style += "background-image:linear-gradient(#0f172a1f 0.2mm, transparent 0.2mm),linear-gradient(90deg, #0f172a1f 0.2mm, transparent 0.2mm);background-size:5mm 5mm;"
    elif guide == "dots":
        style += "background-image:radial-gradient(#0f172a33 0.3mm, transparent 0.3mm);background-size:4mm 4mm;"
    return (
        f'<div class="ia-keep">{label_html}'
        f'<div class="ia-answer-box" style="{style}"></div></div>'
    )


def _render_trace_row(attrs: dict[str, Any]) -> str:
    text = str(attrs.get("text") or "")
    repeats = int(_num(attrs.get("repeats"), 3, 1, 12))
    guide = attrs.get("guide")
    guide = guide if guide in ("dotted", "solid") else "dotted"
    baseline = attrs.get("baseline") is not False
    body = "\u2003".join(_escape(text) for _ in range(repeats))
    style = (
        "letter-spacing:0.5em;"
        + ("border-bottom:0.25mm dotted #94a3b8;" if baseline else "")
    )
    return f'<div class="ia-keep ia-trace-row ia-trace-{guide}" style="{style}">{body}</div>'


def _render_draw_frame(attrs: dict[str, Any]) -> str:
    height = _num(attrs.get("height_mm"), 45, 15, 250)
    background = attrs.get("background")
    background = background if background in ("blank", "grid", "dots") else "blank"
    label = attrs.get("label")
    label_html = (
        f'<span class="ia-answer-label">{_escape(str(label))}</span>'
        if isinstance(label, str) and label.strip()
        else ""
    )
    style = f"min-height:{_mm(height)}mm;"
    if background == "grid":
        style += "background-image:linear-gradient(#0f172a1f 0.2mm, transparent 0.2mm),linear-gradient(90deg, #0f172a1f 0.2mm, transparent 0.2mm);background-size:5mm 5mm;"
    elif background == "dots":
        style += "background-image:radial-gradient(#0f172a33 0.3mm, transparent 0.3mm);background-size:4mm 4mm;"
    return (
        f'<div class="ia-keep">{label_html}'
        f'<div class="ia-draw-frame" style="{style}"></div></div>'
    )


def _render_stimulus(attrs: dict[str, Any], src_map: dict[str, str], children: str) -> str:
    columns = int(_num(attrs.get("columns"), 1, 1, 2))
    bordered = attrs.get("bordered") is not False
    title = attrs.get("title")
    title_html = (
        f'<div class="ia-stimulus-title">{_escape(str(title))}</div>'
        if isinstance(title, str) and title.strip()
        else ""
    )
    artifact_id = attrs.get("artifact_id")
    src = src_map.get(str(artifact_id)) if artifact_id else None
    image_html = (
        f'<img class="ia-stimulus-image" src="{_escape(src)}" alt="">' if src else ""
    )
    border = "border:0.3mm solid #cbd5e1;border-radius:1mm;" if bordered else ""
    column_style = f"column-count:{columns};column-gap:6mm;" if columns == 2 else ""
    return (
        f'<div class="ia-stimulus ia-keep" style="{border}background:#f8fafc;'
        f'padding:2mm;margin:1mm 0;">'
        f"{title_html}{image_html}"
        f'<div class="ia-stimulus-body" style="{column_style}">{children}</div></div>'
    )


def _render_ia_node(
    node: dict[str, Any], src_map: dict[str, str], children: str
) -> str:
    """Render one IntelliAttend content node.

    These nodes are structural (answer space, marks, page breaks) and must
    render even when a client does not understand them, so the PDF never
    silently drops authored content.
    """
    kind = node.get("type")
    attrs = node.get("attrs") or {}
    if kind == "iaImage":
        return _render_image(node, src_map)
    if kind == "iaField":
        label = attrs.get("label") or attrs.get("fallback") or attrs.get("key") or ""
        return f'<span class="ia-field">{_escape(label)}</span>'
    if kind == "iaMarks":
        return f'<span class="ia-marks">({_escape(attrs.get("marks") or "")})</span>'
    if kind == "iaPageBreak":
        return '<div class="ia-page-break"></div>'
    if kind == "iaAnswerLines":
        return _render_answer_lines(attrs)
    if kind == "iaAnswerBox":
        return _render_answer_box(attrs)
    if kind == "iaTraceRow":
        return _render_trace_row(attrs)
    if kind == "iaDrawFrame":
        return _render_draw_frame(attrs)
    if kind == "iaStimulus":
        return _render_stimulus(attrs, src_map, children)
    if kind == "iaBlank":
        return _render_blank(attrs)
    if kind == "iaMatching":
        return _render_matching(attrs)
    if kind == "iaOrdering":
        return _render_ordering(attrs)
    if kind == "iaPictureGrid":
        return _render_picture_grid(attrs, src_map)
    if kind == "iaLabelDiagram":
        return _render_label_diagram(attrs, src_map)
    return children


def _render_node(node: Any, src_map: dict[str, str]) -> str:
    if not isinstance(node, dict):
        return ""
    kind = node.get("type")
    children = "".join(_render_node(child, src_map) for child in node.get("content") or [])

    if kind == "doc":
        return children
    if kind == "text":
        return _render_marks(node, _escape(node.get("text") or ""))
    if kind == "paragraph":
        return f"<p>{children or '&nbsp;'}</p>"
    if kind == "heading":
        level = (node.get("attrs") or {}).get("level", 3)
        level = level if isinstance(level, int) and 2 <= level <= 4 else 3
        return f"<h{level}>{children}</h{level}>"
    if kind == "bulletList":
        return f"<ul>{children}</ul>"
    if kind == "orderedList":
        return f"<ol>{children}</ol>"
    if kind == "listItem":
        return f"<li>{children}</li>"
    if kind == "blockquote":
        return f"<blockquote>{children}</blockquote>"
    if kind == "codeBlock":
        return f"<pre>{children}</pre>"
    if kind == "hardBreak":
        return "<br>"
    if kind == "horizontalRule":
        return "<hr>"
    if kind == "image":
        return _render_image(node, src_map)
    if kind == "inlineMath":
        latex = (node.get("attrs") or {}).get("latex") or ""
        return f'<span class="katex-inline" data-latex="{_escape(latex)}"></span>'
    if kind == "blockMath":
        latex = (node.get("attrs") or {}).get("latex") or ""
        return (
            f'<div class="katex-block" data-latex="{_escape(latex)}" '
            f'data-display="block"></div>'
        )
    if kind == "table":
        return f'<table class="paper-table"><tbody>{children}</tbody></table>'
    if kind == "tableRow":
        return f"<tr>{children}</tr>"
    if kind in ("tableHeader", "tableCell"):
        return _render_table_cell(node, src_map)
    if isinstance(kind, str) and kind.startswith("ia"):
        return _render_ia_node(node, src_map, children)
    # Unknown nodes are always visible. A paper authored by a newer client may
    # contain a node this renderer does not know; printing a marker is honest,
    # silently dropping the content is not.
    label = _escape(kind or "unknown")
    return (
        f'<span class="unknown-node" data-node-type="{label}">'
        f"[Unsupported content: {label}]</span>{children}"
    )


def collect_image_sources(questions: list[dict[str, Any]]) -> set[str]:
    """All image references (URLs and artifact ids) in a version's content."""

    found: set[str] = set()

    def add_artifact(value: Any) -> None:
        if isinstance(value, str) and value:
            found.add(value)

    def walk(node: Any) -> None:
        if not isinstance(node, dict):
            return
        node_type = node.get("type")
        attrs = node.get("attrs") or {}
        if node_type in ("image", "iaImage"):
            src = attrs.get("src")
            if isinstance(src, str) and src:
                found.add(src)
            add_artifact(attrs.get("artifact_id"))
        elif node_type == "iaPictureGrid":
            for item in attrs.get("items") or []:
                if isinstance(item, dict):
                    add_artifact(item.get("artifact_id"))
        elif node_type == "iaLabelDiagram":
            add_artifact(attrs.get("artifact_id"))
        elif node_type == "iaStimulus":
            add_artifact(attrs.get("artifact_id"))
        elif node_type == "iaMatching":
            for key in ("left", "right"):
                for item in attrs.get(key) or []:
                    if isinstance(item, dict):
                        add_artifact(item.get("artifact_id"))
        for child in node.get("content") or []:
            walk(child)

    for question in questions:
        walk(question.get("content_json"))
        options = question.get("options_json")
        if isinstance(options, list):
            for option in options:
                if isinstance(option, dict):
                    add_artifact(option.get("artifact_id"))

    return found


def collect_design_image_sources(elements: list[dict[str, Any]]) -> set[str]:
    """Artifact ids referenced by free-positioned canvas image elements."""
    return {
        str(element.get("artifact_id"))
        for element in elements
        if isinstance(element, dict)
        and element.get("type") == "image"
        and isinstance(element.get("artifact_id"), str)
        and element.get("artifact_id")
    }


def _question_depth_map(questions: list[dict[str, Any]]) -> dict[str, int]:
    """Depth by ``_ia.client_ref`` using ``_ia.parent_ref`` (sub-questions)."""

    parent_of: dict[str, str | None] = {}
    for question in questions:
        meta = _as_dict(_as_dict(question.get("content_json")).get("_ia"))
        ref = meta.get("client_ref")
        if isinstance(ref, str):
            parent = meta.get("parent_ref")
            parent_of[ref] = parent if isinstance(parent, str) else None

    def depth(ref: str, seen: set[str]) -> int:
        parent = parent_of.get(ref)
        if not parent or parent in seen or parent not in parent_of:
            return 0
        return 1 + depth(parent, seen | {ref})

    return {ref: depth(ref, set()) for ref in parent_of}


def _ref_of(question: dict[str, Any]) -> str | None:
    meta = _as_dict(_as_dict(question.get("content_json")).get("_ia"))
    ref = meta.get("client_ref")
    return ref if isinstance(ref, str) else None


def _question_has_children(questions: list[dict[str, Any]]) -> set[str]:
    parents: set[str] = set()
    for question in questions:
        meta = _as_dict(_as_dict(question.get("content_json")).get("_ia"))
        parent = meta.get("parent_ref")
        if isinstance(parent, str):
            parents.add(parent)
    return parents


def _options_html(question: dict[str, Any], src_map: dict[str, str]) -> str:
    """Option list for an option-bearing question, as a two-column grid.

    Shared by the flowing and tabular renderers: a register-style (tabular)
    template used to drop the options entirely, so multiple-choice questions
    printed as bare prompts. ``is_correct`` is never rendered — this is an
    official question paper.
    """
    options = question.get("options_json")
    if not isinstance(options, list) or not options:
        return ""
    items = []
    for index, option in enumerate(options):
        if not isinstance(option, dict):
            continue
        letter = chr(ord("a") + (index % 26))
        artifact_id = option.get("artifact_id")
        image_src = src_map.get(str(artifact_id)) if artifact_id else None
        if image_src:
            body = f'<img class="ia-option-image" src="{_escape(image_src)}" alt="">'
        else:
            body = _escape(option.get("text") or "—")
        items.append(
            f'<div class="mcq-option"><span class="mcq-letter">({letter})</span>'
            f'<span>{body}</span></div>'
        )
    return f'<div class="mcq-options">{"".join(items)}</div>' if items else ""


def _render_question(
    question: dict[str, Any],
    *,
    number: str,
    depth: int,
    has_children: bool,
    src_map: dict[str, str],
    marks_text: str | None = None,
) -> str:
    content = _render_node(question.get("content_json"), src_map)
    options_html = _options_html(question, src_map)

    # A parent that only groups subquestions has no body of its own; its
    # children carry the content. Skipping it avoids a bare number (e.g. "5")
    # above "5(a)" in the flowing layout, matching the tabular renderer.
    plain = re.sub(r"<[^>]+>", "", content).replace("&nbsp;", " ").strip()
    if has_children and not plain and not options_html:
        return ""

    kind = question.get("question_type")
    tag = ""
    if kind in ("numerical", "practical"):
        tag = f'<span class="q-tag">[{kind.title()}]</span>'

    if marks_text is not None:
        marks = _escape(marks_text)
    else:
        marks = "" if has_children else _escape(int(question.get("marks") or 0))
    indent = depth * 8.0
    return (
        f'<div class="q" style="margin-bottom:{_num(question.get("_spacing"), 6, 0, 30)}mm;'
        f'padding-left:{indent}mm">'
        f'<div class="q-num">{_escape(number)}.</div>'
        f'<div class="q-body">{content}{options_html}{tag}</div>'
        f'<div class="q-marks">{marks}</div>'
        f"</div>"
    )


def _meta_text(question: dict[str, Any], key: str) -> str:
    meta = _as_dict(_as_dict(question.get("content_json")).get("_ia"))
    value = meta.get(key)
    return value.strip() if isinstance(value, str) else ""


def _combined_marks_text(
    question: dict[str, Any], child_marks: dict[str, list[int]]
) -> str | None:
    """Marks cell override for a parent with children.

    ``children_list`` prints ``[5+5]``, ``children_sum`` prints ``[10]``,
    ``own`` prints the parent's own marks and anything else leaves the cell
    blank (the historic behaviour for grouped questions).
    """

    meta = _as_dict(_as_dict(question.get("content_json")).get("_ia"))
    ref = meta.get("client_ref")
    kids = child_marks.get(ref) if isinstance(ref, str) else None
    if not kids:
        return None
    mode = meta.get("marks_mode")
    if mode == "children_list":
        return "[" + "+".join(str(int(mark)) for mark in kids) + "]"
    if mode == "children_sum":
        return f"[{sum(int(mark) for mark in kids)}]"
    if mode == "own":
        return str(int(question.get("marks") or 0))
    return None


def _render_tabular_question(
    question: dict[str, Any],
    *,
    number: str,
    show_number: bool,
    has_children: bool,
    src_map: dict[str, str],
    columns: dict[str, Any],
) -> str:
    """One row of the exam-register grid (Q · A/B · text · BCLL · CO · Marks)."""

    match = re.match(r"^(\d+)\(([a-z])\)$", number or "")
    parent_number = match.group(1) if match else (number or "")
    child_letter = match.group(2).upper() if match else ""
    content = _render_node(question.get("content_json"), src_map)
    options_html = _options_html(question, src_map)
    plain = re.sub(r"<[^>]+>", "", content).replace("&nbsp;", " ").strip()
    if has_children and not plain:
        return ""
    marks = int(_num(question.get("marks"), 0, 0, 1000))
    marks_html = (
        f"[{marks}M]" if (columns.get("marks") and not has_children and marks > 0) else ""
    )
    bcll = _meta_text(question, "bcll") if columns.get("bcll") else ""
    co = _meta_text(question, "co") if columns.get("co") else ""
    return (
        '<div class="qt-row">'
        f'<div class="qt-num">{_escape(parent_number if show_number else "")}</div>'
        f'<div class="qt-letter">{_escape(child_letter)}</div>'
        f'<div class="qt-text">{content}{options_html}</div>'
        f'<div class="qt-bcll">{_escape(bcll)}</div>'
        f'<div class="qt-co">{_escape(co)}</div>'
        f'<div class="qt-marks">{_escape(marks_html)}</div>'
        "</div>"
    )


def _inline_header_html(
    design: dict[str, Any],
    *,
    left_logo: str | None,
    right_logo: str | None,
    content_width: float,
    exam: dict[str, Any] | None = None,
) -> str:
    """Header rendered in the document flow (plain/register-style papers).

    Page-margin boxes cannot hold a Roll-No grid, so register papers place the
    header at the start of the body instead; it then appears once, on page 1.
    """

    header = design["header"]
    if not header.get("enabled"):
        return ""
    inst = header["institution"]
    logos = bool(header.get("logos_enabled"))
    left_text = header["left_text"]
    right_text = header["right_text"]
    roll = header["roll_no"]

    left_text_on = left_text.get("enabled") and str(left_text.get("text") or "").strip()
    right_text_on = right_text.get("enabled") and str(right_text.get("text") or "").strip()

    def _logo_html(logo: dict[str, Any], logo_uri: str | None) -> str:
        if not (logos and logo.get("enabled") and logo_uri):
            return ""
        return (
            f'<img class="pheader-logo" src="{logo_uri}"'
            f' style="width:{_mm(_num(logo.get("width"), 20, 5, 60))}mm;'
            f'height:{_mm(_num(logo.get("height"), 20, 5, 60))}mm;object-fit:contain;'
            f'{_transform_css(logo)}">'
        )

    def _text_html(block: dict[str, Any], text_on: Any) -> str:
        if not text_on:
            return ""
        box = (
            f"border:{_border_css({'width': 0.4, 'style': 'solid', 'color': block.get('color', '#000')})};"
            "padding:0.6mm 2mm;border-radius:0.8mm;"
            if block.get("boxed")
            else ""
        )
        return (
            f'<span class="pheader-text" style="{_font_declarations(block)}{box}'
            f'{_transform_css(block)}">'
            f'{_escape(str(block.get("text") or ""))}</span>'
        )

    left_logo_html = _logo_html(header["left_logo"], left_logo)
    right_logo_html = _logo_html(header["right_logo"], right_logo)
    left_text_html = _text_html(left_text, left_text_on)
    right_text_html = _text_html(right_text, right_text_on)
    # Equal side columns keep the institution block truly centred, whichever
    # logo is wider, and keep the regulation box aligned with the right logo.
    side_mm = max(
        _num(header["left_logo"].get("width"), 20, 5, 60) if left_logo_html else 0.0,
        _num(header["right_logo"].get("width"), 20, 5, 60) if right_logo_html else 0.0,
    )

    name = str(inst.get("name") or "")
    details = str(inst.get("details") or "")
    details_color = inst.get("details_color") or ""
    details_style = (
        f"font-size:{_mm(_num(inst.get('details_font_size'), 10, 0, 40))}pt;"
        f"font-weight:{int(_num(inst.get('details_font_weight'), 400, 100, 900))};"
    )
    if details_color:
        details_style += f"color:{details_color};"
    details_html = (
        f'<div class="pheader-details" style="{details_style}">'
        f'{_escape(details).replace(chr(10), "<br>")}</div>'
        if details.strip()
        else ""
    )
    center = (
        f'<div class="pheader-center" style="{_transform_css(inst)}">'
        f'<div class="pheader-name" style="{_font_declarations(inst)}">{_escape(name)}</div>'
        f"{details_html}"
        "</div>"
    )

    roll_html = ""
    if roll.get("enabled"):
        rows = int(_num(roll.get("rows"), 1, 1, 10))
        columns = int(
            _num(roll.get("columns"), _num(roll.get("boxes"), 10, 0, 20), 0, 20)
        )
        columns = max(1, columns)
        show_index = bool(roll.get("show_index"))
        box_style = roll.get("box_style")
        box_style = box_style if box_style in ("box", "underline") else "box"
        box_w = _mm(_num(roll.get("box_width"), 8, 2, 20))
        box_h = _mm(_num(roll.get("box_height"), 6, 2, 20))
        cells = []
        for index in range(rows * columns):
            label = str(index + 1) if show_index else "&nbsp;"
            cells.append(
                f'<i class="rollno-cell rollno-{box_style}" '
                f'style="width:{box_w}mm;height:{box_h}mm">{label}</i>'
            )
        roll_html = (
            '<div class="rollno">'
            f'<span class="rollno-label" style="font-weight:700;">'
            f'{_escape(str(roll.get("label") or "Roll No"))}</span>'
            f'<span class="rollno-grid" style="grid-template-columns:repeat({columns},{box_w}mm);">'
            f'{"".join(cells)}</span>'
            "</div>"
        )

    rows_html = ""
    header_rows = header.get("rows") or []
    if header_rows:
        row_parts = []
        for row in header_rows:
            if not isinstance(row, dict) or row.get("visible") is False:
                continue
            font = _num(row.get("font_size"), 10, 6, 24)
            row_parts.append(
                f'<div class="pheader-extra-row" style="font-size:{_mm(font)}pt;">'
                f'<span style="flex:1;text-align:left;">{_escape(str(row.get("left") or ""))}</span>'
                f'<span style="flex:1;text-align:center;">{_escape(str(row.get("center") or ""))}</span>'
                f'<span style="flex:1;text-align:right;">{_escape(str(row.get("right") or ""))}</span>'
                "</div>"
            )
        rows_html = "".join(row_parts)

    sep = header["separator"]
    border = (
        f"border-bottom:{_border_css(sep)};padding-bottom:{_mm(_num(sep.get('spacing'), 2, 0, 12))}mm;"
        if sep.get("enabled")
        else ""
    )
    codes_html = ""
    if left_text_html or right_text_html:
        # Exam codes sit on their own line above the letterhead so they never
        # press against the logos (matches the printed register layout).
        codes_html = (
            '<div class="pheader-codes">'
            f'<div class="pheader-code-left">{left_text_html}</div>'
            f'<div class="pheader-code-right">{right_text_html}</div>'
            "</div>"
        )
    return (
        f'<div class="pheader" style="{border}margin-bottom:5mm;{_transform_css(header)}">'
        f"{codes_html}"
        f"{rows_html}"
        '<div class="pheader-row" '
        f'style="grid-template-columns:{_mm(side_mm)}mm minmax(0,1fr) {_mm(side_mm)}mm;">'
        f'<div class="pheader-side" style="justify-content:flex-start;">{left_logo_html}</div>'
        f"{center}"
        f'<div class="pheader-side" style="justify-content:flex-end;">{right_logo_html}</div>'
        "</div>"
        f"{roll_html}"
        # Examination details belong to the header block: they print above the
        # separator line, directly under the roll-number grid.
        f"{_exam_block_html(exam)}"
        "</div>"
    )


def _exam_date_label(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        return ""
    text = value.strip()
    try:
        parsed = _date.fromisoformat(text)
    except ValueError:
        return text
    return parsed.strftime("%d/%m/%y")


def _exam_block_html(exam: dict[str, Any] | None) -> str:
    if not exam or not exam.get("enabled"):
        return ""
    rows: list[tuple[str, str]] = []

    def add(label: str, value: Any) -> None:
        if isinstance(value, str) and value.strip():
            rows.append((label, value.strip()))

    add("Date", _exam_date_label(exam.get("date")))
    add("Time", exam.get("time"))
    add("Subject", exam.get("subject_name"))
    add("Maximum marks", exam.get("max_marks"))
    for row in exam.get("extra_rows") or []:
        if isinstance(row, dict) and row.get("visible") is not False:
            label = row.get("label")
            value = row.get("value")
            if isinstance(label, str) and label.strip() and isinstance(value, str):
                rows.append((label.strip(), value.strip()))
    if not rows:
        return ""
    # Balanced two-column layout: consecutive details fill left then right, and
    # a final unpaired detail spans the row on its natural side. Any subset of
    # the selected fields therefore prints without empty cells or blank labels.
    cells: list[str] = []
    total = len(rows)
    for index, (label, value) in enumerate(rows):
        last_unpaired = index == total - 1 and total % 2 == 1
        if last_unpaired:
            right = label in ("Time", "Maximum marks")
        else:
            right = index % 2 == 1
        classes = "exam-item"
        if last_unpaired:
            classes += " full"
        if right:
            classes += " right"
        cells.append(
            f'<div class="{classes}"><span class="exam-label">'
            f"{_escape(label)}:</span><span>{_escape(value)}</span></div>"
        )
    return f'<div class="exam-details" style="{_transform_css(exam)}">{"".join(cells)}</div>'


def build_body_html(
    *,
    sections: list[dict[str, Any]],
    questions: list[dict[str, Any]],
    src_map: dict[str, str],
    paper_instructions: str | None,
    element_spacing: float,
    exam: dict[str, Any] | None = None,
    inline_header_html: str = "",
    tabular: dict[str, Any] | None = None,
    section_styles: list[dict[str, Any]] | None = None,
    canvas_html: str = "",
) -> str:
    parts: list[str] = []
    if canvas_html:
        parts.append(canvas_html)
    if inline_header_html:
        parts.append(inline_header_html)
    exam_html = _exam_block_html(exam)
    if exam_html:
        parts.append(exam_html)
    if paper_instructions and paper_instructions.strip():
        cls = "paper-instructions tabular" if tabular else "paper-instructions"
        parts.append(
            f'<div class="{cls}">{_escape(paper_instructions).replace(chr(10), "<br>")}</div>'
        )

    questions_by_section: dict[str | None, list[dict[str, Any]]] = {}
    for question in questions:
        questions_by_section.setdefault(question.get("section_id"), []).append(question)

    depths = _question_depth_map(questions)
    parents = _question_has_children(questions)
    child_marks: dict[str, list[int]] = {}
    for question in questions:
        meta = _as_dict(_as_dict(question.get("content_json")).get("_ia"))
        parent_ref = meta.get("parent_ref")
        if isinstance(parent_ref, str) and parent_ref:
            child_marks.setdefault(parent_ref, []).append(
                int(question.get("marks") or 0)
            )
    last_parent_number = ""

    for section_index, section in enumerate(sections):
        # The BCLL / CO(s) / Marks headings belong above every section's rows,
        # not only the first, so each section re-emits the grid header.
        table_header_emitted = False
        section_id = section.get("id")
        section_cls = "section-title tabular" if tabular else "section-title"
        styles: dict[str, Any] = {}
        if section_styles:
            section_title = str(section.get("title") or "").strip().lower()
            for index, candidate in enumerate(section_styles):
                if candidate.get("id") == section_id or (
                    section_title
                    and str(candidate.get("title") or "").strip().lower() == section_title
                ):
                    styles = candidate
                    break
            else:
                if section_index < len(section_styles):
                    styles = section_styles[section_index]
        title_style = styles.get("title_style")
        title_decl = _font_declarations(title_style) if title_style else ""
        title_transform = _transform_css(title_style)
        title_align = (
            title_style.get("text_align", "center") if title_style else "center"
        )
        metadata = _as_dict(section.get("metadata_json"))
        marks_meta = _as_dict(metadata.get("marks"))
        attempt = _as_dict(metadata.get("attempt"))
        title_html = _escape(section.get("title") or "")

        marks_text = ""
        if marks_meta.get("display", True):
            formula = marks_meta.get("formula")
            total = marks_meta.get("total")
            if isinstance(formula, str) and formula.strip():
                marks_text = formula.strip()
            elif isinstance(total, int) and not isinstance(total, bool):
                marks_text = str(int(total))
        if marks_text:
            marks_label = str(
                marks_meta.get("label") or styles.get("marks_label") or "Marks"
            )
            marks_align = str(
                marks_meta.get("alignment")
                or styles.get("marks_alignment")
                or "right"
            )
            parts.append(
                f'<div class="section-heading-row">'
                f'<div class="{section_cls}" style="{title_decl}{title_transform}'
                f'text-align:{title_align};display:inline-block;width:100%;">{title_html}</div>'
                f'<div class="section-marks" style="text-align:{marks_align};">'
                f"({_escape(marks_text)} {_escape(marks_label)})</div></div>"
            )
        else:
            parts.append(
                f'<div class="{section_cls}" style="{title_decl}{title_transform}'
                f'text-align:{title_align};display:inline-block;width:100%;">'
                f"{title_html}</div>"
            )
        instructions = section.get("instructions")
        if isinstance(instructions, str) and instructions.strip():
            instr_cls = (
                "section-instructions tabular" if tabular else "section-instructions"
            )
            instr_style = styles.get("instructions_style")
            instr_decl = _font_declarations(instr_style) if instr_style else ""
            instr_transform = _transform_css(instr_style)
            instr_align = (
                instr_style.get("text_align", "center") if instr_style else "center"
            )
            parts.append(
                f'<div class="{instr_cls}" style="{instr_decl}{instr_transform}'
                f'text-align:{instr_align};">'
                f'{_escape(instructions).replace(chr(10), "<br>")}</div>'
            )
        if attempt.get("enabled"):
            answer_count = attempt.get("answer_count")
            if isinstance(answer_count, int) and not isinstance(answer_count, bool):
                default_label = f"Answer any {answer_count} of the following"
            else:
                default_label = "Answer any of the following"
            attempt_label = attempt.get("label") or default_label
            parts.append(
                f'<div class="section-attempt">{_escape(str(attempt_label))}</div>'
            )
        if tabular and not table_header_emitted:
            parts.append(
                '<div class="qt-row qt-head">'
                '<div class="qt-num"></div><div class="qt-letter"></div><div class="qt-text"></div>'
                f'<div class="qt-bcll">{"BCLL" if tabular.get("bcll") else ""}</div>'
                f'<div class="qt-co">{"CO(s)" if tabular.get("co") else ""}</div>'
                f'<div class="qt-marks">{"Marks" if tabular.get("marks") else ""}</div>'
                "</div>"
            )
            table_header_emitted = True

        seen_groups: set[str] = set()
        for question in questions_by_section.get(section_id, []):
            group = question.get("choice_group")
            if isinstance(group, str) and group:
                if group in seen_groups:
                    parts.append('<div class="or">OR</div>')
                else:
                    seen_groups.add(group)
            ref = _ref_of(question)
            number = str(question.get("question_number") or "")
            if tabular:
                match = re.match(r"^(\d+)\(([a-z])\)$", number)
                show_number = True
                if match:
                    parent = match.group(1)
                    if parent == last_parent_number:
                        show_number = False
                    else:
                        last_parent_number = parent
                parts.append(
                    _render_tabular_question(
                        {**question, "_spacing": element_spacing},
                        number=number,
                        show_number=show_number,
                        has_children=(ref in parents) if ref else False,
                        src_map=src_map,
                        columns=tabular,
                    )
                )
                continue
            parts.append(
                _render_question(
                    {**question, "_spacing": element_spacing},
                    number=number,
                    depth=depths.get(ref or "", 0),
                    has_children=(ref in parents) if ref else False,
                    src_map=src_map,
                    marks_text=(
                        _combined_marks_text(question, child_marks)
                        if (ref in parents)
                        else None
                    ),
                )
            )

    return "".join(parts)


# ── HTML assembly ────────────────────────────────────────────────────


def _border_css(border: dict[str, Any], *, enabled: bool = True) -> str:
    if not enabled or border.get("style") == "none" or _num(border.get("width"), 0, 0, 4) <= 0:
        return "none"
    return (
        f"{_num(border.get('width'), 0, 0, 4)}mm "
        f"{border.get('style', 'solid')} {border.get('color', '#000')}"
    )


def _css_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\A ")


def _css_string(text: str) -> str:
    return f'"{_css_escape(text)}"'


def _mm(value: float) -> str:
    """Format a millimetre value for CSS/SVG without float noise."""

    text = f"{float(value):.3f}".rstrip("0").rstrip(".")
    return text or "0"


def _page_number_expression(fmt: str) -> str:
    pieces: list[str] = []
    cursor = 0
    for match in re.finditer(r"\{(page|pages)\}", fmt):
        literal = fmt[cursor : match.start()]
        if literal:
            pieces.append(_css_string(literal))
        pieces.append("counter(page)" if match.group(1) == "page" else "counter(pages)")
        cursor = match.end()
    tail = fmt[cursor:]
    if tail:
        pieces.append(_css_string(tail))
    return " ".join(pieces) if pieces else _css_string(fmt)


def _font_declarations(block: dict[str, Any]) -> str:
    # The style attribute is emitted with double quotes, so the CSS font stack
    # must use single quotes. Unescaped inner double quotes truncate the whole
    # declaration and silently drop every font/border rule.
    family = FONT_CSS.get(block.get("font_family"), FONT_CSS["inter"]).replace('"', "'")
    return (
        f"font-family:{family};"
        f"font-size:{_num(block.get('font_size'), 9, 6, 32)}pt;"
        f"font-weight:{int(_num(block.get('font_weight'), 400, 100, 900))};"
        f"font-style:{'italic' if block.get('italic') else 'normal'};"
        f"text-decoration:{'underline' if block.get('underline') else 'none'};"
        f"line-height:{_num(block.get('line_height'), 1.35, 0.8, 3)};"
        f"letter-spacing:{_num(block.get('letter_spacing'), 0, -1, 4)}mm;"
        f"color:{block.get('color', '#475569')};"
    )


def _transform_css(block: dict[str, Any] | None) -> str:
    """Free-position offsets applied to a flow element, matching the preview."""

    if not block:
        return ""
    x = _num(block.get("offset_x"), 0, -400, 400)
    y = _num(block.get("offset_y"), 0, -400, 400)
    rotation = _num(block.get("rotation"), 0, -180, 180)
    if x == 0 and y == 0 and rotation == 0:
        return ""
    return (
        f"transform:translate({_mm(x)}mm,{_mm(y)}mm) rotate({_mm(rotation)}deg);"
        "transform-origin:top left;"
    )



def _hex_rgba(value: str, opacity: float) -> str:
    text = (value or "#ffffff").lstrip("#")
    if len(text) != 6:
        text = "ffffff"
    try:
        red, green, blue = (int(text[i : i + 2], 16) for i in (0, 2, 4))
    except ValueError:
        red = green = blue = 255
    return f"rgba({red},{green},{blue},{_num(opacity, 0, 0, 1)})"


def _canvas_elements_html(
    elements: list[dict[str, Any]],
    margins: dict[str, float],
    src_map: dict[str, str],
) -> str:
    """Absolutely positioned free-form elements.

    ``page:all`` elements use ``position:fixed`` so Chromium paints them on
    every printed page; ``page:first`` elements stay in the page-1 flow.
    """

    parts: list[str] = []
    for element in sorted(elements, key=lambda item: item.get("z", 0)):
        left = margins["left"] + element["x"]
        top = margins["top"] + element["y"]
        position = "fixed" if element.get("page") == "all" else "absolute"
        style = (
            f"position:{position};left:{_mm(left)}mm;top:{_mm(top)}mm;"
            f"width:{_mm(element['width'])}mm;box-sizing:border-box;"
            f"z-index:{8 + int(element.get('z', 0))};"
        )
        if element.get("rotation"):
            style += (
                f"transform:rotate({_mm(element['rotation'])}deg);"
                "transform-origin:top left;"
            )
        element_type = element["type"]
        if element_type == "line":
            style += f"height:0;border-top:{_border_css(element['border'])};"
            parts.append(f'<div class="canvas-el" style="{style}"></div>')
        elif element_type == "text":
            style += (
                "height:auto;white-space:pre-wrap;overflow-wrap:anywhere;"
                f"{_font_declarations(element)}"
                f"text-align:{element['text_align']};"
            )
            parts.append(
                f'<div class="canvas-el" style="{style}">{_escape(element["text"])}</div>'
            )
        elif element_type == "image":
            style += (
                f"height:{_mm(element['height'])}mm;"
                f"border:{_border_css(element['border'])};"
                f"border-radius:{_mm(element['radius'])}mm;"
                f"background-color:{_hex_rgba(element['fill'], max(0.04, element['fill_opacity']))};"
            )
            artifact_id = element.get("artifact_id")
            src = src_map.get(str(artifact_id)) if artifact_id else None
            if src:
                parts.append(
                    f'<img class="canvas-el" src="{src}" alt="" '
                    f'style="{style}object-fit:{element.get("fit", "contain")};">'
                )
            else:
                # Keep the frame so the page geometry is unchanged; the empty
                # box is a visible cue that an asset is missing, not a crash.
                parts.append(f'<div class="canvas-el" style="{style}"></div>')
        else:
            radius = "50%" if element_type == "ellipse" else f"{_mm(element['radius'])}mm"
            style += (
                f"height:{_mm(element['height'])}mm;"
                f"background-color:{_hex_rgba(element['fill'], element['fill_opacity'])};"
                f"border:{_border_css(element['border'])};border-radius:{radius};"
            )
            parts.append(f'<div class="canvas-el" style="{style}"></div>')
    return "".join(parts)


def _resolve_design_tokens(design: dict[str, Any], context: dict[str, str]) -> dict[str, Any]:
    """Resolve header/footer/exam tokens against the examination context."""

    doc = copy.deepcopy(design)
    header = doc.get("header")
    if isinstance(header, dict):
        for slot in ("left_text", "right_text"):
            block = header.get(slot)
            if isinstance(block, dict) and block.get("enabled"):
                block["text"] = _resolve_tokens(block.get("text"), context)
        institution = header.get("institution")
        if isinstance(institution, dict):
            institution["name"] = _resolve_tokens(institution.get("name"), context)
            institution["details"] = _resolve_tokens(institution.get("details"), context)
        for row in header.get("rows", []) or []:
            if isinstance(row, dict):
                for slot in ("left", "center", "right"):
                    row[slot] = _resolve_tokens(row.get(slot), context)
    footer = doc.get("footer")
    if isinstance(footer, dict):
        for slot in ("left_text", "center_text", "right_text"):
            block = footer.get(slot)
            if isinstance(block, dict):
                block["text"] = _resolve_tokens(block.get("text"), context)
        page_number = footer.get("page_number")
        if isinstance(page_number, dict):
            page_number["format"] = _resolve_tokens(page_number.get("format"), context)
    exam = doc.get("exam")
    if isinstance(exam, dict):
        for key in (
            "date",
            "time",
            "subject_name",
            "subject_code",
            "course",
            "duration",
            "max_marks",
        ):
            exam[key] = _resolve_tokens(exam.get(key), context)
        for row in exam.get("extra_rows", []) or []:
            if isinstance(row, dict):
                row["label"] = _resolve_tokens(row.get("label"), context)
                row["value"] = _resolve_tokens(row.get("value"), context)
    for section in doc.get("sections", []) or []:
        if isinstance(section, dict):
            section["title"] = _resolve_tokens(section.get("title"), context)
    return doc


def build_pdf_html(
    *,
    design: dict[str, Any],
    paper: dict[str, Any],
    version_no: int,
    sections: list[dict[str, Any]],
    questions: list[dict[str, Any]],
    src_map: dict[str, str],
    left_logo: str | None,
    right_logo: str | None,
    paper_instructions: str | None = None,
) -> str:
    """Build the self-contained HTML document for one paper version."""

    design = normalise_design(design)
    token_context = _paper_token_context(paper)
    design = _resolve_design_tokens(design, token_context)
    page = design["page"]
    header = design["header"]
    footer = design["footer"]
    body = design["body"]

    width_mm, height_mm = PAPER_DIMENSIONS[page["size"]]
    if page["orientation"] == "landscape":
        width_mm, height_mm = height_mm, width_mm

    margins = page["margins"]
    content_width = width_mm - margins["left"] - margins["right"]
    body_top_gap = 5.0  # matches PageSheet's body `pt: 5mm`

    top_margin = margins["top"] + (header["height"] if header["enabled"] else 0) + body_top_gap
    bottom_margin = margins["bottom"] + (footer["height"] if footer["enabled"] else 0)

    header_css = ""
    if header["enabled"]:
        institution = header["institution"]
        vertical = {"top": "top", "center": "middle", "bottom": "bottom"}[
            header["vertical_align"]
        ]
        left_logo_block = header["left_logo"]
        right_logo_block = header["right_logo"]
        left_col = (
            _num(left_logo_block.get("width"), 20, 5, 60)
            if (left_logo_block.get("enabled") and left_logo)
            else 0.0
        )
        # The IntelliAttend logo is fixed and always visible, so its stored
        # "enabled" flag is ignored here (only a missing image hides it).
        right_col = (
            _num(right_logo_block.get("width"), 20, 5, 60) if right_logo else 0.0
        )
        # Equal outer columns keep the institution block centred on the page,
        # matching the live preview regardless of which logo is wider.
        if left_col > 0 and right_col > 0:
            side_col = max(left_col, right_col)
            left_col = side_col
            right_col = side_col
        center_col = max(10.0, content_width - left_col - right_col)
        sep = header["separator"]
        rule = f";border-bottom:{_border_css(sep)}" if sep.get("enabled") else ""
        header_name = str(institution.get("name") or "")
        header_details = str(institution.get("details") or "")
        header_content = header_name
        if header_details.strip():
            header_content = f"{header_name}\n{header_details}"

        parts = []
        if left_col > 0:
            parts.append(
                f"@top-left {{ content:url(\"{left_logo}\"); width:{_mm(left_col)}mm;"
                f" height:{_mm(top_margin)}mm; padding-top:{_mm(margins['top'])}mm;"
                f" box-sizing:border-box; vertical-align:{vertical}{rule}; }}"
            )
        parts.append(
            f"@top-center {{ content:{_css_string(header_content)}; width:{_mm(center_col)}mm;"
            f" height:{_mm(top_margin)}mm; padding-top:{_mm(margins['top'])}mm;"
            f" box-sizing:border-box; vertical-align:{vertical};"
            f" text-align:{institution.get('text_align', 'center')};"
            f"{_font_declarations(institution)}white-space:pre-line;overflow-wrap:anywhere{rule}; }}"
        )
        if right_col > 0:
            parts.append(
                f"@top-right {{ content:url(\"{right_logo}\"); width:{_mm(right_col)}mm;"
                f" height:{_mm(top_margin)}mm; padding-top:{_mm(margins['top'])}mm;"
                f" box-sizing:border-box; vertical-align:{vertical}{rule}; }}"
            )
        header_css = " ".join(parts)

    exam = dict(design["exam"])
    for key, value in (
        ("subject_name", paper.get("subject_name")),
        ("subject_code", paper.get("subject_code")),
        ("date", paper.get("exam_date")),
        ("time", paper.get("exam_time")),
        ("course", paper.get("course")),
        ("duration", paper.get("duration")),
        ("max_marks", paper.get("max_marks")),
    ):
        if isinstance(value, str) and value.strip():
            exam[key] = value.strip()
    for key, value in list(exam.items()):
        exam[key] = _resolve_tokens(value, token_context)
    # Examination metadata is printed under the letterhead whenever the setup
    # provided any of it, even if the template left its details block off.
    if any(
        isinstance(exam.get(key), str) and exam[key].strip()
        for key in ("date", "time", "subject_name", "subject_code", "course", "duration", "max_marks")
    ):
        exam["enabled"] = True

    inline_header_html = ""
    left_text_on = bool(header["left_text"].get("enabled")) and bool(
        str(header["left_text"].get("text") or "").strip()
    )
    right_text_on = bool(header["right_text"].get("enabled")) and bool(
        str(header["right_text"].get("text") or "").strip()
    )
    header_uses_side_content = (
        left_text_on
        or right_text_on
        or bool(header["roll_no"].get("enabled"))
        or bool(header.get("rows"))
    )
    if body["layout"] == "tabular" or header_uses_side_content:
        # Roll-No grids and side text boxes cannot live in page-margin boxes,
        # so these headers render in the body flow instead and print once, at
        # the top of page 1.
        inline_header_html = _inline_header_html(
            design,
            left_logo=left_logo,
            right_logo=right_logo,
            content_width=content_width,
            exam=exam,
        )
        header_css = ""
        top_margin = margins["top"]

    # The letterhead prints on the first page only; later pages start directly
    # with the remaining questions. Page-margin boxes are scoped to :first so
    # the header never repeats, while the footer/page number stays on every page.
    first_page_css = ""
    base_top_margin = top_margin

    footer_css = ""
    if footer["enabled"]:
        page_number = footer["page_number"]
        third = content_width / 3
        sep = footer["separator"]
        rule = f";border-top:{_border_css(sep)}" if sep.get("enabled") else ""

        def _bottom_box(
            side: str, content_value: str, block: dict[str, Any], align: str
        ) -> str:
            return (
                f"@bottom-{side} {{ content:{content_value}; width:{_mm(third)}mm;"
                f" height:{_mm(bottom_margin)}mm; padding-bottom:{_mm(margins['bottom'])}mm;"
                f" box-sizing:border-box; vertical-align:bottom; text-align:{align};"
                f"{_font_declarations(block)}white-space:pre-line;overflow-wrap:anywhere{rule}; }}"
            )

        parts = []
        left_text = footer["left_text"]
        center_text = footer["center_text"]
        right_text = footer["right_text"]
        if left_text.get("enabled") and str(left_text.get("text") or "").strip():
            parts.append(
                _bottom_box(
                    "left",
                    _css_string(str(left_text.get("text") or "")),
                    left_text,
                    left_text.get("text_align", "left"),
                )
            )
        if center_text.get("enabled") and str(center_text.get("text") or "").strip():
            parts.append(
                _bottom_box(
                    "center",
                    _css_string(str(center_text.get("text") or "")),
                    center_text,
                    center_text.get("text_align", "center"),
                )
            )
        right_parts: list[str] = []
        right_style = right_text
        right_value = str(right_text.get("text") or "")
        if right_text.get("enabled") and right_value.strip():
            if page_number.get("enabled"):
                right_value = f"{right_value} "
            right_parts.append(_css_string(right_value))
        if page_number.get("enabled"):
            right_parts.append(
                _page_number_expression(
                    str(page_number.get("format") or "Page {page} of {pages}")
                )
            )
            right_style = page_number
        if right_parts:
            parts.append(_bottom_box("right", " ".join(right_parts), right_style, "right"))
        footer_css = " ".join(parts)

    print_sides = page["print_sides"]
    page_border = page["border"]

    def _page_background(top_offset_mm: float) -> str:
        """Page background plus the optional border frame.

        An ``@page`` background is anchored to the page's content box, so the
        artwork is shifted by the active margins to start at the physical page
        origin. The frame is then inset from the *page edge* exactly as the
        designer draws it, rather than inset inside the text area (which made
        the border cross the letterhead and the question rows).
        """
        css = f"background-color:{page['background']};"
        if not page_border.get("enabled"):
            return css + "background-image:none;"
        inset = _num(page_border.get("inset"), 4, 0, 20)
        dash = ""
        if page_border.get("style") == "dashed":
            dash = ' stroke-dasharray="3 2"'
        elif page_border.get("style") == "dotted":
            dash = ' stroke-dasharray="0.6 1.6" stroke-linecap="round"'
        rect_w = max(1.0, width_mm - 2 * inset)
        rect_h = max(1.0, height_mm - 2 * inset)
        border_width = _num(page_border.get("width"), 0.5, 0.1, 5)
        border_color = page_border.get("color", "#0f172a")
        svg = (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{_mm(width_mm)}mm"'
            f' height="{_mm(height_mm)}mm" viewBox="0 0 {_mm(width_mm)} {_mm(height_mm)}">'
            f'<rect x="{_mm(inset)}" y="{_mm(inset)}" width="{_mm(rect_w)}"'
            f' height="{_mm(rect_h)}" fill="none" stroke="{border_color}"'
            f' stroke-width="{_mm(border_width)}"{dash}/></svg>'
        )
        return css + (
            f'background-image:url("data:image/svg+xml,{quote(svg, safe="")}");'
            "background-repeat:no-repeat;"
            f"background-position:-{_mm(margins['left'])}mm -{_mm(top_offset_mm)}mm;"
            f"background-size:{_mm(width_mm)}mm {_mm(height_mm)}mm;"
        )

    if header_css:
        # Page 1 uses the taller letterhead margin; reposition the frame for
        # that page so it stays 4 mm from the sheet edge instead of drifting
        # down with the content box.
        first_page_css = (
            f"@page:first {{ margin-top:{_mm(top_margin)}mm; "
            f"{_page_background(top_margin)} {header_css} }}"
        )
        base_top_margin = margins["top"]

    background_css = _page_background(base_top_margin)

    tabular_columns = (
        {
            "bcll": bool(body["outcome_columns"]["bcll"]),
            "co": bool(body["outcome_columns"]["co"]),
            "marks": bool(body["outcome_columns"]["marks"]),
        }
        if body["layout"] == "tabular"
        else None
    )

    section_styles = [
        {
            "id": section["id"],
            "title": section.get("title", ""),
            "title_style": section["title_style"],
            "instructions_style": section["instructions_style"],
        }
        for section in design.get("sections", [])
    ]
    canvas_html = _canvas_elements_html(design.get("elements", []), margins, src_map)

    body_html = build_body_html(
        sections=sections,
        questions=questions,
        src_map=src_map,
        paper_instructions=_resolve_tokens(paper_instructions, token_context),
        element_spacing=body["element_spacing"],
        # Details print inside the inline header; only page-margin headers
        # (which cannot host them) fall back to the body flow.
        exam=exam if not inline_header_html else None,
        inline_header_html=inline_header_html,
        tabular=tabular_columns,
        section_styles=section_styles,
        canvas_html=canvas_html,
    )

    katex_js, katex_css = _katex_assets()
    body_height = max(40.0, height_mm - top_margin - bottom_margin)
    image_max_height = max(30.0, body_height - 30)

    css = f"""
{katex_css}
@page {{
  size: {width_mm}mm {height_mm}mm;
  margin: {base_top_margin}mm {margins['right']}mm {bottom_margin}mm {margins['left']}mm;
  {background_css}
  {footer_css}
}}
{first_page_css}
* {{ box-sizing: border-box; }}
html, body {{ margin:0; padding:0; }}
body {{
  font-family:{FONT_CSS.get(body.get("font_family"), FONT_CSS["inter"])};
  font-size:{_num(body.get("font_size"), 11, 6, 24)}pt;
  font-weight:{int(_num(body.get("font_weight"), 400, 100, 900))};
  line-height:{_num(body.get("line_height"), 1.6, 0.9, 3)};
  letter-spacing:{_num(body.get("letter_spacing"), 0, -1, 4)}mm;
  color:{body.get("color", "#0f172a")};
  text-align:{body.get("text_align", "left")};
  -webkit-print-color-adjust:exact; print-color-adjust:exact;
}}
.content {{ position:relative; z-index:2; }}
.exam-details {{ display:grid; grid-template-columns:1fr 1fr; column-gap:8mm; row-gap:2mm;
  margin-top:2.5mm; margin-bottom:1mm; font-size:1em; font-weight:700; break-inside:avoid; }}
.exam-item {{ display:flex; gap:1.5mm; min-width:0; }}
/* Balanced columns: the second cell of each pair aligns right; an unpaired
   final detail spans the row on its natural side. */
.exam-item.right {{ justify-content:flex-end; text-align:right; }}
.exam-item.full {{ grid-column:1 / -1; }}
.exam-item span:last-child {{ min-width:0; overflow-wrap:anywhere; }}
.exam-label {{ font-weight:inherit; white-space:nowrap; }}
.paper-instructions {{ font-size:0.86em; font-style:italic; opacity:0.72; margin:0 0 3.5mm;
  line-height:1.5; white-space:pre-line; }}
.paper-instructions.tabular {{ font-style:normal; opacity:1; }}
.section-title {{ text-align:center; font-weight:700; letter-spacing:0.04em; text-transform:uppercase;
  margin-top:0; margin-bottom:1mm; break-after:avoid; }}
.section-title.tabular {{ text-transform:none; }}
.section-instructions {{ font-size:0.86em; font-style:italic; opacity:0.72; margin:0 0 2.5mm;
  white-space:pre-line; break-after:avoid; }}
.section-instructions.tabular {{ text-align:center; font-style:normal; opacity:1; margin-top:0; }}
.section-heading-row {{ margin-top:4mm; break-after:avoid; break-inside:avoid; }}
.section-marks {{ font-weight:600; white-space:nowrap; margin-bottom:2.5mm; }}
.section-attempt {{ font-size:0.86em; font-style:italic; opacity:0.8; margin:0 0 2.5mm 0;
  break-after:avoid; text-align:center; }}
.q {{ display:grid; grid-template-columns:9mm 1fr 10mm; column-gap:2mm;
  align-items:start; break-inside:avoid; }}
.q-num {{ font-weight:600; }}
.q-body {{ min-width:0; }}
.q-marks {{ text-align:right; }}
.q-tag {{ font-size:0.72em; opacity:0.62; margin-left:2mm; }}
.or {{ text-align:center; font-weight:700; font-size:0.9em; margin:1.5mm 0; break-inside:avoid; }}
.pheader {{ display:block; }}
.pheader-codes {{ display:flex; justify-content:space-between; align-items:flex-start;
  gap:3mm; margin-bottom:4mm; }}
.pheader-code-left {{ flex:1 1 auto; min-width:0; text-align:left; }}
.pheader-code-right {{ flex:0 0 auto; text-align:right; }}
.pheader-row {{ display:grid; align-items:center; column-gap:3mm; }}
.pheader-side {{ display:flex; align-items:center; min-width:0; }}
.pheader-logo {{ display:block; object-fit:contain; }}
.pheader-text {{ display:inline-block; white-space:pre-line; }}
.pheader-center {{ min-width:0; text-align:center; }}
.pheader-name {{ line-height:1.2; }}
.pheader-details {{ line-height:1.4; }}
.rollno {{ display:flex; align-items:center; justify-content:center; gap:2.5mm; margin-top:1mm; }}
.rollno-boxes {{ display:flex; }}
.rollno-boxes i {{ width:8mm; height:6mm; border:0.3mm solid {body.get('color', '#0f172a')};
  margin-left:-0.3mm; box-sizing:border-box; display:inline-block; }}
.rollno-grid {{ display:grid; gap:0; }}
.rollno-cell {{ box-sizing:border-box; display:flex; align-items:center; justify-content:center;
  font-size:0.62em; border:0.3mm solid {body.get('color', '#0f172a')};
  border-radius:0; margin:0 -0.3mm -0.3mm 0; }}
.rollno-underline {{ border:none; border-bottom:0.3mm solid {body.get('color', '#0f172a')}; }}
.pheader-extra-row {{ display:flex; gap:4mm; margin-top:0.8mm; width:100%; }}
.qt-row {{ display:grid; grid-template-columns:6mm 4mm minmax(0,1fr) 12mm 15mm 14mm;
  column-gap:1.5mm; align-items:start; break-inside:avoid; margin-bottom:1mm; }}
.qt-head {{ font-weight:700; font-size:0.82em;
  padding-bottom:1mm; margin-bottom:2mm; }}
.qt-num, .qt-letter {{ font-weight:600; }}
.qt-text {{ min-width:0; }}
.qt-marks {{ text-align:right; }}
.mcq-options {{ display:grid; grid-template-columns:1fr 1fr; column-gap:4mm; margin-top:1mm;
  margin-bottom:0.5mm; font-size:0.92em; }}
.mcq-option {{ display:flex; gap:1.5mm; break-inside:avoid; }}
.mcq-letter {{ flex:0 0 auto; }}
.paper-image {{ display:block; max-width:100%; max-height:{image_max_height}mm; margin:0.5mm 0; object-fit:contain; }}
.image-missing {{ font-size:0.8em; opacity:0.6; }}
.ia-answer-lines {{ margin:0.5mm 0; }}
.ia-answer-lines .answer-line {{ height:var(--answer-line-gap, 8mm); box-sizing:border-box;
  border-bottom:0.2mm solid #94a3b8; }}
.ia-answer-lines-unruled .answer-line {{ border-bottom:none; }}
.ia-answer-label {{ font-size:0.85em; color:#475569; margin-right:2mm; }}
.ia-answer-box {{ border:0.3mm solid #cbd5e1; border-radius:0.6mm; }}
.ia-trace-row {{ font-size:1.4em; letter-spacing:0.5em; padding:1mm 0; white-space:pre-wrap; }}
.ia-trace-dotted {{ color:#94a3b8; }}
.ia-draw-frame {{ border:0.3mm solid #cbd5e1; border-radius:0.6mm; }}
.ia-stimulus {{ color:#0f172a; }}
.ia-stimulus-title {{ font-weight:700; margin-bottom:1mm; }}
.ia-stimulus-image {{ display:block; max-width:100%; max-height:60mm; object-fit:contain; margin:1mm 0; }}
.ia-keep {{ break-inside:avoid; page-break-inside:avoid; }}
.ia-page-break {{ break-after:page; height:0; }}
.ia-field, .ia-marks {{ white-space:nowrap; }}
.unknown-node {{ display:inline-block; padding:0 1mm; border:0.3mm dashed #b45309;
  color:#b45309; font-size:0.85em; }}
.ia-blank {{ display:inline-block; height:1.05em; vertical-align:baseline; margin:0 1mm;
  border-bottom:0.25mm dotted #475569; text-align:center; }}
.ia-blank-line {{ border-bottom-style:solid; }}
.ia-blank-box {{ border:0.25mm solid #475569; height:1.15em; padding:0 1.5mm; }}
.ia-matching {{ width:100%; border-collapse:collapse; margin:1mm 0; break-inside:avoid;
  font-size:0.95em; }}
.ia-matching th, .ia-matching td {{ padding:0.8mm 1.5mm; vertical-align:top; text-align:left; }}
.ia-matching th {{ font-weight:700; border-bottom:0.25mm solid #64748b; }}
.ia-matching .ia-match-answer {{ width:22mm; border-bottom:0.2mm dotted #94a3b8; }}
.ia-matching .ia-match-letter {{ font-weight:600; }}
.ia-ordering {{ margin:1mm 0; break-inside:avoid; }}
.ia-order-item {{ display:flex; align-items:flex-start; gap:2mm; margin:0.8mm 0; }}
.ia-order-box {{ width:6mm; height:5mm; flex:0 0 auto; border:0.3mm solid #475569;
  display:inline-block; }}
.ia-order-text {{ min-width:0; }}
.ia-picture-grid {{ display:grid; gap:2.5mm; margin:1mm 0; break-inside:avoid; }}
.ia-picture-item {{ margin:0; border:0.25mm solid #cbd5e1; border-radius:1mm; padding:1.2mm;
  text-align:center; break-inside:avoid; display:flex; flex-direction:column;
  align-items:center; justify-content:center; gap:0.8mm; }}
.ia-picture-image {{ max-width:100%; object-fit:contain; }}
.ia-picture-missing {{ display:flex; align-items:center; justify-content:center;
  min-height:12mm; width:100%; color:#94a3b8; font-size:0.8em; }}
.ia-picture-caption {{ font-size:0.82em; }}
.ia-picture-missing-inline {{ color:#94a3b8; font-size:0.85em; }}
.ia-label-diagram {{ margin:1mm 0; break-inside:avoid; }}
.ia-label-canvas {{ position:relative; display:inline-block; max-width:100%; }}
.ia-label-image {{ display:block; max-width:100%; }}
.ia-label-missing {{ display:flex; align-items:center; justify-content:center;
  min-height:30mm; border:0.25mm dashed #94a3b8; color:#94a3b8; font-size:0.85em; }}
.ia-label-marker {{ position:absolute; transform:translate(-50%,-50%); width:5mm; height:5mm;
  border:0.3mm solid #0f172a; border-radius:50%; background:#fff; font-size:0.7em;
  display:flex; align-items:center; justify-content:center; }}
.ia-label-bank {{ margin-top:1mm; font-size:0.9em; }}
.ia-label-bank-item {{ display:inline-block; margin-right:4mm; }}
.ia-option-image {{ max-width:100%; max-height:20mm; object-fit:contain; vertical-align:middle; }}
.paper-table {{ border-collapse:collapse; margin:0.5mm 0; max-width:100%; }}
.paper-table th, .paper-table td {{ border:0.3mm solid #64748b; padding:0.6mm 1.2mm;
  vertical-align:top; }}
.paper-table th {{ font-weight:700; }}
.paper-table tr {{ break-inside:avoid; }}
p {{ margin:0 0 0.5mm 0; white-space:pre-wrap; }}
h2, h3, h4 {{ margin:0 0 0.5mm 0; font-size:1.05em; break-after:avoid; }}
ul, ol {{ margin:0.5mm 0; padding-left:5mm; }}
blockquote {{ margin:0.5mm 0; padding-left:3mm; border-left:0.6mm solid #cbd5e1; }}
pre {{ margin:0.5mm 0; padding:1mm; background:#f1f5f9; font-size:0.9em; white-space:pre-wrap; }}
hr {{ border:0; border-top:0.3mm solid #cbd5e1; margin:1mm 0; }}
.katex-inline {{ white-space:nowrap; }}
.katex-block {{ margin:1mm 0; text-align:center; }}
"""

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="generator" content="IntelliAttend Phase 11">
<title>{_escape(paper.get("paper_code") or "Question Paper")} · Version {version_no}</title>
<style>{css}</style>
<script>{katex_js}</script>
</head>
<body data-print-sides="{_escape(print_sides)}">
<main class="content">
{body_html}
</main>
<script>
window.__IA_RENDER_MATH = function () {{
  if (!window.katex) return 0;
  var rendered = 0;
  document.querySelectorAll('[data-latex]').forEach(function (el) {{
    var latex = el.getAttribute('data-latex') || '';
    var display = el.getAttribute('data-display') === 'block';
    try {{
      katex.render(latex, el, {{ throwOnError: false, displayMode: display, strict: 'ignore' }});
      rendered += 1;
    }} catch (err) {{
      el.textContent = latex;
    }}
  }});
  return rendered;
}};
</script>
</body>
</html>"""

# ── Chromium rendering ───────────────────────────────────────────────

_RENDER_LOCK = asyncio.Lock()


async def render_html_to_pdf(html_content: str) -> bytes:
    """Print the self-contained HTML to PDF with headless Chromium."""

    if not settings.PDF_ENABLED:
        raise PdfRenderError("PDF_DISABLED", "PDF generation is disabled")

    try:
        from playwright.async_api import async_playwright
    except ImportError as exc:  # pragma: no cover - deployment guard
        raise PdfRenderError(
            "PDF_RENDERER_UNAVAILABLE",
            "The PDF renderer (Playwright) is not installed",
        ) from exc

    async def _render() -> bytes:
        async with async_playwright() as playwright:
            launch: dict[str, Any] = {
                "headless": True,
                "args": ["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu"],
            }
            if settings.PDF_BROWSER_EXECUTABLE.strip():
                launch["executable_path"] = settings.PDF_BROWSER_EXECUTABLE.strip()
            elif settings.PDF_BROWSER_CHANNEL.strip():
                launch["channel"] = settings.PDF_BROWSER_CHANNEL.strip()
            try:
                browser = await playwright.chromium.launch(**launch)
            except Exception as exc:  # noqa: BLE001 - mapped to a stable error
                logger.warning("PDF browser launch failed: %s", exc)
                raise PdfRenderError(
                    "PDF_RENDERER_UNAVAILABLE",
                    "No headless browser is available for PDF generation",
                ) from exc
            try:
                page = await browser.new_page()
                await page.set_content(html_content, wait_until="load")
                await page.evaluate(
                    "async () => { if (document.fonts && document.fonts.ready) "
                    "{ await document.fonts.ready; } }"
                )
                await page.evaluate(
                    "() => { if (window.__IA_RENDER_MATH) { window.__IA_RENDER_MATH(); } }"
                )
                await page.evaluate(
                    "async () => { await Promise.all(Array.from(document.images).map("
                    "(img) => img.complete ? null : new Promise((resolve) => {"
                    "img.addEventListener('load', resolve, {once:true});"
                    "img.addEventListener('error', resolve, {once:true}); }))); }"
                )
                return await page.pdf(
                    print_background=True,
                    prefer_css_page_size=True,
                    margin={"top": "0", "right": "0", "bottom": "0", "left": "0"},
                )
            finally:
                await browser.close()

    try:
        async with _RENDER_LOCK:
            pdf = await asyncio.wait_for(
                _render(), timeout=settings.PDF_RENDER_TIMEOUT_SECONDS
            )
    except TimeoutError as exc:
        raise PdfRenderError("PDF_RENDER_TIMEOUT", "PDF rendering timed out") from exc
    except PdfRenderError:
        raise
    except Exception as exc:  # noqa: BLE001
        logger.warning("PDF rendering failed: %s", exc)
        raise PdfRenderError("PDF_RENDER_FAILED", "The PDF could not be rendered") from exc

    if not pdf.startswith(b"%PDF-"):
        raise PdfRenderError("PDF_RENDER_FAILED", "The renderer did not return a PDF")
    return pdf


def count_pdf_pages(pdf_bytes: bytes) -> int:
    """Page count via pypdf (also used by tests)."""

    from pypdf import PdfReader

    try:
        return len(PdfReader(io.BytesIO(pdf_bytes)).pages)
    except Exception:  # noqa: BLE001 - page count is metadata, never fatal
        return 0


def image_data_uri(data: bytes, mime: str) -> str:
    encoded = base64.b64encode(data).decode("ascii")
    return f"data:{mime or 'application/octet-stream'};base64,{encoded}"


def logo_data_uri(
    data: bytes,
    mime: str,
    width_mm: float,
    height_mm: float,
    fit: str = "contain",
) -> str:
    """Resize a logo to its physical size so `content: url(...)` is exact.

    Chromium renders a margin-box image at its intrinsic pixel size (96 dpi);
    pre-sizing to the template's millimetres keeps the header faithful without
    relying on unsupported `object-fit` inside page margin boxes.
    """

    try:
        from PIL import Image, ImageOps

        target_w = max(1, round(_num(width_mm, 20, 5, 60) * 96 / 25.4))
        target_h = max(1, round(_num(height_mm, 20, 5, 60) * 96 / 25.4))
        image = Image.open(io.BytesIO(data)).convert("RGBA")
        if fit == "cover":
            sized = ImageOps.fit(image, (target_w, target_h), method=Image.LANCZOS)
        else:
            sized = image.copy()
            sized.thumbnail((target_w, target_h), Image.LANCZOS)
            canvas = Image.new("RGBA", (target_w, target_h), (0, 0, 0, 0))
            canvas.paste(
                sized,
                ((target_w - sized.width) // 2, (target_h - sized.height) // 2),
                sized,
            )
            sized = canvas
        out = io.BytesIO()
        sized.save(out, format="PNG")
        return image_data_uri(out.getvalue(), "image/png")
    except Exception:  # noqa: BLE001 - fall back to the original bytes
        return image_data_uri(data, mime)


def fallback_logo_uri(
    side: str, width_mm: float = 20.0, height_mm: float = 20.0, fit: str = "contain"
) -> str | None:
    name = "college_crest.png" if side == "left" else "logo_square.png"
    path = BRANDING_DIR / name
    try:
        return logo_data_uri(path.read_bytes(), "image/png", width_mm, height_mm, fit)
    except OSError:
        return None


def clone_design(design: dict[str, Any]) -> dict[str, Any]:
    return copy.deepcopy(design)
