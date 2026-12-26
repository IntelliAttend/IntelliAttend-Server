"""Static printable card artifact.

Renders a credit-card-sized PNG from the immutable card snapshot, using the
Pillow + qrcode libraries already in requirements. The browser can print it or
wrap it in a PDF; the server never invents identity data at render time —
everything comes from the snapshot taken at issue.

Data-driven templates carry a ``design`` document in the snapshot and are
rendered from it. Legacy themes without a design keep the original renderer.
"""
from __future__ import annotations

import base64
import io
import os
import textwrap
from pathlib import Path
from typing import Any

import qrcode
from PIL import Image, ImageDraw, ImageFont

from app.models.id_card import IdCardDomain

WIDTH, HEIGHT = 1012, 638
WHITE = (255, 255, 255)
DARK = (17, 24, 39)
MUTED = (100, 116, 139)
ACCENT = (15, 118, 110)

# Physical artwork is mounted here (see docker-compose.local.yml).
STATIC_DIR = Path(
    os.environ.get(
        "IDCARD_STATIC_DIR",
        str(Path(__file__).resolve().parents[3] / "static" / "idcard-assets"),
    )
)
RENDER_SCALE = 2  # 2x design units for a crisp printable artifact


def _font(size: int, bold: bool = False) -> ImageFont.ImageFont:
    candidates = (
        ["arialbd.ttf", "seguisb.ttf"] if bold else ["arial.ttf", "segoeui.ttf"]
    )
    for name in candidates:
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _resolve_asset(src: str | None) -> Image.Image | None:
    """Load a design asset from a data URL or the mounted static folder."""
    if not src:
        return None
    try:
        if src.startswith("data:image/"):
            raw = src.split(",", 1)[1]
            return Image.open(io.BytesIO(base64.b64decode(raw))).convert("RGBA")
        name = src.rsplit("/", 1)[-1]
        path = STATIC_DIR / name
        if path.is_file():
            return Image.open(path).convert("RGBA")
    except Exception:
        return None
    return None


_FIELD_KEYS = {
    "name": "name",
    "rollNumber": "roll_number",
    "className": "year",
    "section": "section",
    "department": "department",
    "designation": "designation",
    "admissionNo": "admission_number",
    "phone": "phone",
    "dob": "dob",
    "validUpto": "valid_upto",
    "email": "email",
}


def _field_value(
    field: str, subject: dict[str, Any], card: IdCardDomain,
    branding_name: str | None, design: dict[str, Any], qr_value: str | None,
) -> str:
    if field == "institutionName":
        return branding_name or ""
    if field == "institutionTagline":
        return str((design.get("meta") or {}).get("branding", {}).get("tagline") or "")
    if field == "institutionAddress":
        return ""
    if field == "institutionPhone":
        return str(subject.get("phone") or "")
    if field == "cardNumber":
        return card.card_number
    if field == "qr":
        return qr_value or card.card_number
    key = _FIELD_KEYS.get(field)
    value = subject.get(key) if key else None
    return "" if value is None else str(value)


def _draw_text_element(
    draw: ImageDraw.ImageDraw, image: Image.Image, element: dict[str, Any],
    raw: str, scale: int, design: dict[str, Any],
) -> None:
    x, y = int(element["x"] * scale), int(element["y"] * scale)
    w, h = int(element["w"] * scale), int(element["h"] * scale)
    if w <= 0 or h <= 0 or not raw:
        return

    value = f"{element.get('prefix') or ''}{raw}{element.get('suffix') or ''}"
    if element.get("uppercase") or element.get("format") == "uppercase":
        value = value.upper()
    size = max(6, int(element.get("fontSize") or design.get("typography", {}).get("base_size") or 12) * scale)
    if element.get("autoFit") and value:
        approx_chars = max(1, w // max(4, size // 2))
        if len(value) > approx_chars:
            size = max(6, int(size * approx_chars / len(value)))
    bold = int(element.get("fontWeight") or 500) >= 700
    font = _font(size, bold)
    color = element.get("color") or "#0F172A"
    align = element.get("align") or "left"
    padding = 6 * scale

    label = str(element.get("label") or "")
    label_color = element.get("labelColor") or color
    value_x = padding
    if label:
        label_w = int((element.get("labelWidth") or 0) * scale)
        ld_probe = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
        ld_probe.text((0, 0), label, font=font, fill=label_color)
        ld_probe.text((0, 0), ":", font=font, fill=color)
        # Label occupies labelWidth design units, then ':' then the value.
        value_x = padding + (label_w or 80 * scale) + 12 * scale

    lines: list[str] = []
    if element.get("wrap") or "\n" in value:
        for paragraph in value.split("\n"):
            wrapped = textwrap.wrap(paragraph, width=max(4, (w - value_x) // max(1, size // 2)))
            lines.extend(wrapped or [""])
    else:
        lines = [value]
    line_h = int(size * float(element.get("lineHeight") or 1.2))

    # Render into a small layer so rotation does not disturb the card.
    layer = Image.new("RGBA", (w + padding * 2, h + padding * 2), (0, 0, 0, 0))
    ld = ImageDraw.Draw(layer)
    for index, line in enumerate(lines):
        ly = padding + index * line_h
        if ly > h + padding:
            break
        if label and index == 0:
            ld.text((padding, ly), label, font=font, fill=label_color)
            colon_x = value_x - 12 * scale
            ld.text((colon_x, ly), ":", font=font, fill=color)
        box = ld.textbbox((0, 0), line, font=font)
        tw = box[2] - box[0]
        lx = value_x
        if not label:
            if align == "center":
                lx = padding + (w - tw) // 2
            elif align == "right":
                lx = padding + w - tw
        ld.text((lx, ly), line, font=font, fill=color)

    rotation = float(element.get("rotation") or 0)
    if rotation:
        layer = layer.rotate(-rotation, expand=True, resample=Image.BICUBIC)
        image.paste(layer, (x - padding, y - padding), layer)
    else:
        image.paste(layer, (x, y), layer)


def render_design_png(
    snapshot: dict[str, Any], card: IdCardDomain,
    branding_name: str | None = None, qr_value: str | None = None,
) -> bytes | None:
    """Render a data-driven template snapshot. Returns None when not applicable."""
    design = (snapshot.get("template") or {}).get("design")
    if not isinstance(design, dict) or not isinstance(design.get("sides"), dict):
        return None
    canvas = design.get("canvas") or {}
    cw, ch = int(canvas.get("width") or 0), int(canvas.get("height") or 0)
    if cw <= 0 or ch <= 0:
        return None

    scale = RENDER_SCALE
    subject = snapshot.get("subject") or {}
    img = Image.new("RGBA", (cw * scale, ch * scale), (255, 255, 255, 255))

    for side in ("front", "back"):
        doc = (design["sides"].get(side) or {})
        side_img = Image.new("RGBA", img.size, (255, 255, 255, 255))
        bg = _resolve_asset(doc.get("background"))
        if bg is not None:
            bg = bg.resize(img.size, Image.LANCZOS)
            side_img.alpha_composite(bg)
        else:
            panel = (design.get("palette") or {}).get("panel") or "#FFFFFF"
            ImageDraw.Draw(side_img).rectangle([0, 0, *img.size], fill=panel)

        elements = sorted(
            [e for e in (doc.get("elements") or []) if e.get("visible") is not False],
            key=lambda e: int(e.get("z") or 0),
        )
        for element in elements:
            try:
                _draw_element(side_img, element, scale, design, subject, card, branding_name, qr_value)
            except Exception:
                # One bad element must not invalidate the whole card artifact.
                continue

        # The front is the printable face; the back is rendered for completeness.
        if side == "front":
            img = side_img

    buffer = io.BytesIO()
    img.convert("RGB").save(buffer, format="PNG")
    return buffer.getvalue()


def _draw_element(
    image: Image.Image, element: dict[str, Any], scale: int,
    design: dict[str, Any], subject: dict[str, Any], card: IdCardDomain,
    branding_name: str | None, qr_value: str | None,
) -> None:
    kind = element.get("type")
    x, y = int(element["x"] * scale), int(element["y"] * scale)
    w, h = int(element["w"] * scale), int(element["h"] * scale)
    if w <= 0 or h <= 0:
        return
    draw = ImageDraw.Draw(image, "RGBA")

    if kind == "shape":
        shape = element.get("shape") or "rect"
        box = [x, y, x + w, y + h]
        fill = element.get("fill")
        opacity = int(255 * float(element.get("opacity") if element.get("opacity") is not None else 1))
        if fill:
            f = _rgba(fill, opacity)
            if shape == "ellipse":
                draw.ellipse(box, fill=f)
            elif shape == "roundedRect":
                draw.rounded_rectangle(box, radius=int((element.get("radius") or 8) * scale), fill=f)
            else:
                draw.rectangle(box, fill=f)
        if element.get("stroke"):
            outline = _rgba(element["stroke"], opacity)
            width = max(1, int(element.get("strokeWidth") or 1) * scale)
            if shape == "ellipse":
                draw.ellipse(box, outline=outline, width=width)
            else:
                draw.rectangle(box, outline=outline, width=width)
        return

    if kind == "qr":
        value = qr_value or card.card_number
        qr = qrcode.make(value).convert("RGBA").resize((w, h), Image.LANCZOS)
        image.paste(qr, (x, y), qr)
        return

    if kind in ("photo", "image", "logo"):
        src = element.get("asset")
        if kind == "logo" and not src:
            src = (design.get("meta") or {}).get("branding", {}).get("logo")
        asset = _resolve_asset(src)
        if kind == "photo":
            photo = subject.get("photo") or subject.get("photo_url")
            if photo:
                asset = _resolve_asset(str(photo)) or asset
        if asset is not None:
            fit = element.get("fit") or "contain"
            if fit == "cover":
                ratio = max(w / asset.width, h / asset.height)
            else:
                ratio = min(w / asset.width, h / asset.height)
            asset = asset.resize(
                (max(1, int(asset.width * ratio)), max(1, int(asset.height * ratio))),
                Image.LANCZOS,
            )
            layer = Image.new("RGBA", image.size, (0, 0, 0, 0))
            layer.paste(asset, (x + (w - asset.width) // 2, y + (h - asset.height) // 2))
            image.alpha_composite(layer)
        elif kind == "logo":
            draw.rectangle([x, y, x + w, y + h], outline=(148, 163, 184, 255), width=scale)
            font = _font(max(8, 12 * scale), True)
            box = draw.textbbox((0, 0), "LOGO", font=font)
            draw.text(
                (x + (w - (box[2] - box[0])) // 2, y + (h - (box[3] - box[1])) // 2),
                "LOGO", font=font, fill=(148, 163, 184, 255),
            )
        else:
            initials = "".join(p[0] for p in str(subject.get("name") or "").split()[:2]).upper()
            radius = int((element.get("radius") or 8) * scale)
            draw.rounded_rectangle(
                [x, y, x + w, y + h], radius=radius,
                fill=(226, 232, 240, 255), outline=(255, 255, 255, 255), width=2 * scale,
            )
            font = _font(max(10, int(w * 0.22)), True)
            box = draw.textbbox((0, 0), initials or "?", font=font)
            draw.text(
                (x + (w - (box[2] - box[0])) // 2, y + (h - (box[3] - box[1])) // 2),
                initials or "?", font=font, fill=(100, 116, 139, 255),
            )
        return

    if kind in ("text", "field"):
        if kind == "field" and element.get("field"):
            if element.get("dynamic") is False:
                raw = str(element.get("text") or "")
            else:
                raw = _field_value(
                    str(element["field"]), subject, card, branding_name, design, qr_value,
                )
                if not raw and element["field"] == "institutionTagline":
                    raw = str((design.get("meta") or {}).get("branding", {}).get("tagline") or "")
        else:
            raw = str(element.get("text") or "")
        _draw_text_element(draw, image, element, raw, scale, design)


def _rgba(value: str, opacity: int) -> tuple[int, int, int, int]:
    value = value.lstrip("#")
    try:
        if len(value) == 3:
            value = "".join(ch * 2 for ch in value)
        rgb = tuple(bytes.fromhex(value))[:3]
    except ValueError:
        rgb = DARK
    return (*rgb, opacity)


def render_card_png(
    card: IdCardDomain, *, branding_name: str | None = None, qr_value: str | None = None
) -> bytes:
    """Render the card to PNG bytes."""
    snapshot: dict[str, Any] = card.data_snapshot or {}

    designed = render_design_png(snapshot, card, branding_name=branding_name, qr_value=qr_value)
    if designed is not None:
        return designed

    subject = snapshot.get("subject", {})
    template = snapshot.get("template", {})
    palette = template.get("palette") or {}
    accent_hex = (palette.get("accent") or "#0F766E").lstrip("#")
    try:
        accent = tuple(bytes.fromhex(accent_hex))[:3]
    except ValueError:
        accent = ACCENT

    image = Image.new("RGB", (WIDTH, HEIGHT), WHITE)
    draw = ImageDraw.Draw(image)
    draw.rectangle([0, 0, WIDTH, 18], fill=accent)
    draw.rectangle([0, HEIGHT - 18, WIDTH, HEIGHT], fill=accent)

    draw.text((60, 60), branding_name or "IntelliAttend", font=_font(34, True), fill=DARK)
    draw.text((60, 110), (template.get("name") or "Identity Card").upper(), font=_font(22), fill=MUTED)

    draw.text((60, 205), str(subject.get("name") or ""), font=_font(58, True), fill=DARK)
    role_label = str(subject.get("role") or card.person_role).replace("_", " ").title()
    draw.text((60, 285), role_label, font=_font(30), fill=accent)

    lines: list[str] = []
    for key, label in (
        ("roll_number", "Roll No"),
        ("employee_id", "Employee ID"),
        ("department", "Department"),
        ("section", "Section"),
        ("designation", "Designation"),
    ):
        value = subject.get(key)
        if value:
            lines.append(f"{label}: {value}")
    y = 350
    for line in lines[:5]:
        draw.text((60, y), line, font=_font(26), fill=DARK)
        y += 42

    draw.text((60, HEIGHT - 92), f"VALID UPTO: {card.valid_until.date() if card.valid_until else '-'}",
              font=_font(22), fill=MUTED)

    # QR encodes a signed token when QR governance is available; the legacy
    # card number remains the fallback so existing artwork keeps working.
    qr = qrcode.make(qr_value or card.card_number)
    qr = qr.resize((190, 190))
    image.paste(qr.convert("RGB"), (WIDTH - 250, HEIGHT - 240))
    draw.text((WIDTH - 250, HEIGHT - 40), card.card_number, font=_font(20, True), fill=DARK)

    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()
