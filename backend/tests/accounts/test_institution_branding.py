"""Institution branding pipeline — pure processing, validation and letterhead checks."""

from __future__ import annotations

import io
import re

import pytest
from fastapi import HTTPException
from PIL import Image

from app.core.timekernel.clock import validate_timezone
from app.modules.accounts.exports import _institution_lines
from app.modules.institution_settings.router import (
    InstitutionProfileUpdate,
    _validate_profile_patch,
)
from app.services.branding_asset_service import (
    bake_watermark,
    brand_url,
    dominant_color,
    normalise_image,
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
    with pytest.raises(HTTPException):
        _validate_profile_patch(InstitutionProfileUpdate(timezone="IST"))
    with pytest.raises(HTTPException):
        _validate_profile_patch(InstitutionProfileUpdate(primary_color="teal"))
    with pytest.raises(HTTPException):
        _validate_profile_patch(InstitutionProfileUpdate(watermark_opacity=5))
    with pytest.raises(HTTPException):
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


def test_jpg_white_background_watermark_has_no_grey_box():
    import io

    from PIL import Image

    from app.services.branding_asset_service import bake_watermark, normalise_image

    buf = io.BytesIO()
    Image.new("RGB", (40, 40), (255, 255, 255)).save(buf, format="JPEG")
    cleaned = normalise_image(buf.getvalue())
    wm = bake_watermark(cleaned, 18)
    with Image.open(io.BytesIO(wm)) as img:
        assert img.getpixel((0, 0))[3] == 0  # white paper -> transparent, no grey box
        assert max(a for _, _, _, a in img.convert("RGBA").getdata()) <= 47  # 18% of 255


def test_legal_fields_cannot_be_edited_through_profile_patch():
    body = InstitutionProfileUpdate(**{
        "display_name": "Shantiniketan", "legal_name": "HACKED", "code": "HACK",
        "slug": "hacked", "affiliation_board": "HACK", "affiliation_code": "HACK",
    })  # type: ignore[call-arg]
    patch = _validate_profile_patch(body)
    assert set(patch) == {"display_name"}


def test_pdf_without_logo_or_watermark_does_not_crash():
    from app.modules.accounts.exports import _header, _PdfBuilder

    pdf = _PdfBuilder()
    pdf.new_page()
    _header(pdf, None, "Fee Receipt", "2026-27", None)
    pdf.watermark()
    out = pdf.build()
    assert out.startswith(b"%PDF-1.4") and b"/Im4" not in out


def test_pdf_cancelled_and_draft_stamps():
    from app.modules.accounts.exports import _header, _PdfBuilder

    inst = _Inst()
    inst.id = "shantiniketan-cbse"
    inst._branding_logo_bytes = _png()
    inst._branding_watermark_bytes = bake_watermark(_png(), 16)
    inst._branding_watermark_mode = "auto"
    inst._branding_watermark_apply_to = {"receipts": True}
    for stamp in ("CANCELLED", "DRAFT"):
        pdf = _PdfBuilder()
        pdf.new_page()
        _header(pdf, inst, "Fee Receipt", "", None)
        pdf.watermark(status=stamp)
        out = pdf.build()
        assert f"({stamp})".encode() in out


def test_migration_is_additive_only_and_reversible():
    import importlib.util
    from pathlib import Path
    path = Path(__file__).resolve().parents[2] / "alembic" / "versions" / "qa0122_institution_branding_profile.py"
    spec = importlib.util.spec_from_file_location("qa0122_mig", path)
    mig = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mig)

    assert mig.down_revision == "qa0121_board_security_event_location"
    assert "ADD COLUMN IF NOT EXISTS" in mig._UP
    assert "DROP COLUMN" not in mig._UP and "DROP TABLE" not in mig._UP
    assert "ALTER COLUMN" not in mig._UP
    assert callable(mig.downgrade)


def test_watermark_regeneration_changes_cache_bust_url(monkeypatch):
    import asyncio
    import hashlib
    from types import SimpleNamespace

    from app.modules.institution_settings import router as r

    class FakeArtifact:
        def __init__(self, data: bytes):
            self.storage_path = f"shantiniketan-cbse/branding/{hashlib.sha256(data).hexdigest()[:8]}.png"
            self.sha256 = hashlib.sha256(data).hexdigest()

    stored: list[FakeArtifact] = []

    async def fake_fetch(path):
        return _png(), "image/png"

    async def fake_store(session, *, png_bytes, file_name, kind, institution_id, actor_id):
        art = FakeArtifact(png_bytes)
        stored.append(art)
        return art

    monkeypatch.setattr("app.services.branding_asset_service.fetch_asset_bytes", fake_fetch)
    monkeypatch.setattr("app.services.branding_asset_service.store_artifact", fake_store)
    inst = SimpleNamespace(
        id="shantiniketan-cbse", watermark_mode="auto", watermark_opacity=16,
        watermark_placement="center", watermark_auto_storage_path="old", watermark_url=None,
    )
    ctx = SimpleNamespace(institution_id="shantiniketan-cbse", user_id="usr_1")
    class FakeSession:
        async def execute(self, _stmt):
            return SimpleNamespace(scalar_one_or_none=lambda: "shantiniketan-cbse/branding/old.png")
    asyncio.run(r._regenerate_watermark(FakeSession(), inst, ctx, "usr_1"))
    first = inst.watermark_url
    assert first and "?v=" in first and "X-Amz" not in first
    # Force different baked bytes by changing opacity
    inst.watermark_opacity = 28
    asyncio.run(r._regenerate_watermark(FakeSession(), inst, ctx, "usr_1"))
    second = inst.watermark_url
    assert second != first, "opacity change must regenerate watermark and change ?v= hash"


def test_public_branding_asset_headers_and_404(monkeypatch):
    import asyncio
    from types import SimpleNamespace

    from fastapi import HTTPException

    from app.api.v1 import public_branding as pb

    class FakeCtx:
        def __enter__(self): return self
        def __exit__(self, *a): return False

    class FakeSession:
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def get(self, _model, iid):
            return SimpleNamespace(
                id=iid, watermark_mode="auto",
                watermark_auto_storage_path=None, watermark_custom_storage_path=None,
                institution_banner_storage_path=None,
            )
        async def execute(self, _stmt):
            return SimpleNamespace(scalar_one_or_none=lambda: "shantiniketan-cbse/branding/logo.png")

    monkeypatch.setattr("app.api.v1.public_branding.system_context", lambda _n: FakeCtx())
    monkeypatch.setattr("app.api.v1.public_branding.get_session_factory", lambda: (lambda: FakeSession()))
    monkeypatch.setattr("app.api.v1.public_branding.fetch_asset_bytes",
                        lambda _p: asyncio.sleep(0, result=None if not _p else (_png(), "image/png")))

    async def run():
        resp = await pb.get_institution_branding_asset("shantiniketan-cbse", "logo", v="abc123")
        assert resp.headers["Access-Control-Allow-Origin"] == "*"
        assert "immutable" in resp.headers["Cache-Control"]
        assert resp.media_type == "image/png"
        for bad in ("../etc/passwd", "bad id!"):
            try:
                await pb.get_institution_branding_asset(bad, "logo", v=None)
                raise AssertionError("expected 400")
            except HTTPException as exc:
                assert exc.status_code == 400
        try:
            await pb.get_institution_branding_asset("shantiniketan-cbse", "seal", v=None)
            raise AssertionError("expected 404")
        except HTTPException as exc:
            assert exc.status_code == 404
        try:
            await pb.get_institution_branding_asset("shantiniketan-cbse", "banner", v=None)
            raise AssertionError("expected 404 when banner unset")
        except HTTPException as exc:
            assert exc.status_code == 404
    asyncio.run(run())


def test_banner_and_custom_watermark_lifecycle(monkeypatch):
    import asyncio
    import hashlib
    from types import SimpleNamespace

    from fastapi import UploadFile

    from app.modules.institution_settings import router as r

    class FakeSession:
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def get(self, _model, iid): return inst
        async def commit(self): pass
        async def execute(self, _stmt):
            return SimpleNamespace(scalar_one_or_none=lambda: None, scalars=lambda: SimpleNamespace(all=lambda: []))

    class FakeFactory:
        def __call__(self): return FakeSession()

    class FakeArtifact:
        def __init__(self, data, kind):
            self.storage_path = f"shantiniketan-cbse/branding/{kind}_{hashlib.sha256(data).hexdigest()[:8]}.png"
            self.sha256 = hashlib.sha256(data).hexdigest()

    inst = SimpleNamespace(
        id="shantiniketan-cbse", name="Shantiniketan", legal_name="Shantiniketan High School",
        display_name="Shantiniketan", code=None, slug="shantiniketan-cbse", status="configuring",
        institution_type="k12", affiliation_board="CBSE", affiliation_code="130730",
        motto=None, managing_trust_name=None, established_year=None, website_url=None,
        district=None, admissions_phone=None, whatsapp_number=None,
        contact_email=None, contact_phone=None, address_line1=None, address_line2=None,
        city=None, state=None, postal_code=None, country="IN", timezone="Asia/Kolkata",
        official_codes={}, logo_url=None, primary_color=None,
        institution_banner_storage_path=None, banner_url=None,
        watermark_custom_storage_path=None, watermark_auto_storage_path=None,
        watermark_url=None, watermark_mode="auto", watermark_opacity=16,
        watermark_placement="center", watermark_apply_to={"receipts": True},
    )
    ctx = SimpleNamespace(institution_id="shantiniketan-cbse", user_id="usr_1")

    async def fake_upload(session, *, data, file_name, mime_type, kind, entity_type, owner_id, institution_id, actor_id):
        return FakeArtifact(data, kind)

    async def fake_set_setting(key, value, **kwargs):
        return None

    async def fake_get_setting(key, session=None):
        return ""

    monkeypatch.setattr("app.modules.institution_settings.router.get_session_factory", lambda: (lambda: FakeSession()))
    monkeypatch.setattr("app.services.branding_asset_service.ArtifactService.upload", fake_upload)
    monkeypatch.setattr("app.modules.institution_settings.router.set_setting", fake_set_setting)
    monkeypatch.setattr("app.modules.institution_settings.router.get_setting", fake_get_setting)
    monkeypatch.setattr("app.modules.institution_settings.router._artifact_sha", lambda s, iid, path: "abcdef123456" if path else None)

    upload = UploadFile(filename="banner.png", file=__import__("io").BytesIO(_png()))
    payload = asyncio.run(r.upload_institution_banner(upload, ctx))
    assert inst.banner_url and "?v=" in inst.banner_url
    assert payload["branding"]["banner_url"] == inst.banner_url
    payload = asyncio.run(r.remove_institution_banner(ctx))
    assert inst.banner_url is None and inst.institution_banner_storage_path is None
    assert payload["branding"]["banner_url"] is None

    wm = UploadFile(filename="wm.png", file=__import__("io").BytesIO(_png()))
    payload = asyncio.run(r.upload_custom_watermark(wm, ctx))
    assert inst.watermark_mode == "custom" and inst.watermark_url and "?v=" in inst.watermark_url
    payload = asyncio.run(r.remove_custom_watermark(ctx))
    assert inst.watermark_mode == "auto" and inst.watermark_custom_storage_path is None
