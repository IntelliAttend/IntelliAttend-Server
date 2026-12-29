"""Institution branding pipeline — pure processing, validation and letterhead checks."""

from __future__ import annotations

import io
import re

import pytest
from PIL import Image

from app.core.timekernel.clock import validate_timezone
from app.modules.accounts.exports import _institution_lines
from app.modules.institution_settings.router import InstitutionProfileUpdate, _validate_profile_patch
from app.services.branding_asset_service import (
    bake_watermark, brand_url, dominant_color, normalise_image,
)


def _png(colour=(20, 120, 110, 255), size=(64, 64), bg=(255, 255, 255, 255)) -> bytes:
    img = Image.new("RGBA", size, bg)
    for x in range(8, 48):
        for y in range(8, 48):
            img.putpixel((x, y), colour)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_normalise_and_dominant_colour_and_watermark():
    cleaned = normalise_image(_png())
    with Image.open(io.BytesIO(cleaned)) as img:
        assert img.format == "PNG"
        assert img.mode == "RGBA"
        assert img.getexif() == {}
    assert re.fullmatch(r"#[0-9A-F]{6}", dominant_color(cleaned))
    wm = bake_watermark(cleaned, 16)
    with Image.open(io.BytesIO(wm)) as img:
        assert img.format == "PNG" and img.mode == "RGBA"
        alphas = [a for _, _, _, a in img.convert("RGBA").getdata()]
        assert max(alphas) <= 42  # 16% of 255
        assert max(alphas) > 0
        # White background has been made transparent (no grey box on receipts).
        assert img.getpixel((0, 0))[3] == 0
    assert brand_url("shantiniketan-cbse", "logo", "abcdef1234567890") == (
        "/api/v1/public/branding/shantiniketan-cbse/logo?v=abcdef123456"
    )
    assert "X-Amz-Expires" not in brand_url("x", "logo", "abc")


def test_normalise_rejects_garbage():
    from app.services.branding_asset_service import BrandingAssetError
    with pytest.raises(BrandingAssetError):
        normalise_image(b"not an image")


def test_profile_validation():
    assert validate_timezone("Asia/Kolkata") == "Asia/Kolkata"
    with pytest.raises(ValueError):
        validate_timezone("IST")
    with pytest.raises(Exception):
        _validate_profile_patch(InstitutionProfileUpdate(timezone="IST"))
    with pytest.raises(Exception):
        _validate_profile_patch(InstitutionProfileUpdate(primary_color="teal"))
    with pytest.raises(Exception):
        _validate_profile_patch(InstitutionProfileUpdate(watermark_opacity=5))
    with pytest.raises(Exception):
        _validate_profile_patch(InstitutionProfileUpdate(official_codes={"pan_number": "BAD"}))
    patch = _validate_profile_patch(InstitutionProfileUpdate(
        timezone="Asia/Kolkata", watermark_opacity=16, primary_color="#0F766E",
        official_codes={"udise_code": "12345678901", "pan_number": "ABCDE1234F"},
    ))
    assert patch["timezone"] == "Asia/Kolkata"
    assert patch["official_codes"]["udise_code"] == "12345678901"


class _Inst:
    name = "Sri Shantiniketan CBSE School"
    display_name = "Shantiniketan CBSE"
    managing_trust_name = "Run by Sri Shantiniketan Educational Society"
    affiliation_board = "CBSE"
    affiliation_code = "130730"
    address_line1 = "Kanthi Nagar"
    address_line2 = None
    city = "Nandyal"
    district = "Nandyal"
    state = "Andhra Pradesh"
    postal_code = "518502"
    contact_phone = "+91 7013437554"
    contact_email = "admin@shantiniketan.intelliattend.com"
    website_url = "https://shantiniketan.edu.in"
    official_codes = {"board_school_code": "13073", "udise_code": "28123405678"}


def test_institution_lines_enrichment():
    lines = _institution_lines(_Inst())
    assert lines[0].startswith("Run by")
    assert "Shantiniketan CBSE" in lines[1]
    assert "CBSE" in lines[2] and "130730" in lines[2] and "13073" in lines[2] and "28123405678" in lines[2]
    assert "Nandyal" in lines[3] and "518502" in lines[3]
    assert "https://shantiniketan.edu.in" in lines[4]


def test_pdf_watermark_and_duplicate_stamp():
    from app.modules.accounts.exports import _header, _PdfBuilder

    inst = _Inst()
    inst.id = "shantiniketan-cbse"
    inst._branding_logo_bytes = _png()
    inst._branding_watermark_bytes = bake_watermark(_png(), 16)
    inst._branding_watermark_mode = "auto"
    inst._branding_watermark_apply_to = {"receipts": True, "vouchers": True, "id_cards": False}
    pdf = _PdfBuilder()
    pdf.new_page()
    _header(pdf, inst, "Fee Receipt", "2026-27", None)
    pdf.watermark(status="DUPLICATE")
    out = pdf.build()
    assert out.startswith(b"%PDF-1.4")
    assert b"/Im4" in out  # pre-composited tenant watermark XObject
    assert b"(DUPLICATE)" in out  # non-editable system status stamp
    assert b"Run by Sri Shantiniketan Educational Society" in out
