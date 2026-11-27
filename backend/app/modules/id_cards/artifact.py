"""Static printable card artifact.

Renders a credit-card-sized PNG from the immutable card snapshot, using the
Pillow + qrcode libraries already in requirements. The browser can print it or
wrap it in a PDF; the server never invents identity data at render time —
everything comes from the snapshot taken at issue.
"""

from __future__ import annotations

import io
from typing import Any

import qrcode
from PIL import Image, ImageDraw, ImageFont

from app.models.id_card import IdCardDomain

WIDTH, HEIGHT = 1012, 638
WHITE = (255, 255, 255)
DARK = (17, 24, 39)
MUTED = (100, 116, 139)
ACCENT = (15, 118, 110)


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


def render_card_png(
    card: IdCardDomain, *, branding_name: str | None = None, qr_value: str | None = None
) -> bytes:
    """Render the card to PNG bytes."""
    snapshot: dict[str, Any] = card.data_snapshot or {}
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
