"""Single-source-of-truth institution branding & watermark asset pipeline.

Uploaded logos/banners/watermarks are normalised with Pillow (magic-byte
verified, EXIF stripped), stored as tenant-scoped `artifacts`, and exposed via
stable cache-busted public branding URLs. Never persist R2 presigned URLs.
"""

from __future__ import annotations

import io
import logging
from typing import Any

from PIL import Image, ImageOps, UnidentifiedImageError

from app.services.storage.artifact_service import ArtifactService, ArtifactServiceError
from app.services.storage.r2_client import download_from_r2

logger = logging.getLogger(__name__)

MAX_BYTES = 5 * 1024 * 1024
ALLOWED_FORMATS = frozenset({"PNG", "JPEG", "WEBP"})
DEFAULT_COLOR = "#0F766E"


class BrandingAssetError(Exception):
    def __init__(self, code: str, message: str, status_code: int = 422):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


def normalise_image(data: bytes) -> bytes:
    """Verify real image bytes, drop EXIF/orientation, return clean PNG bytes."""
    if not data or len(data) > MAX_BYTES:
        raise BrandingAssetError("FILE_TOO_LARGE", "Image must be between 1 byte and 5 MB")
    try:
        with Image.open(io.BytesIO(data)) as raw:
            if raw.format not in ALLOWED_FORMATS:
                raise BrandingAssetError("UNSUPPORTED_TYPE", "Only PNG, JPG and WebP images are allowed")
            img = ImageOps.exif_transpose(raw)
            img = img.convert("RGBA")
            img.thumbnail((2048, 2048), Image.Resampling.LANCZOS)
            out = io.BytesIO()
            img.save(out, format="PNG", optimize=True)
            return out.getvalue()
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise BrandingAssetError("MAGIC_MISMATCH", "File content is not a valid image") from exc


def dominant_color(png_bytes: bytes) -> str:
    """Extract the dominant saturated, non-white, non-black colour as #RRGGBB."""
    try:
        with Image.open(io.BytesIO(png_bytes)) as raw:
            img = raw.convert("RGBA").resize((64, 64))
            buckets: dict[tuple[int, int, int], int] = {}
            for r, g, b, a in img.getdata():
                if a < 128:
                    continue
                hi, lo = max(r, g, b), min(r, g, b)
                if hi > 240 and lo > 225:  # near-white background
                    continue
                if hi < 35:  # near-black ink
                    continue
                key = (r // 24 * 24, g // 24 * 24, b // 24 * 24)
                buckets[key] = buckets.get(key, 0) + 1
            if not buckets:
                return DEFAULT_COLOR
            best = max(buckets, key=buckets.get)
            return f"#{best[0]:02X}{best[1]:02X}{best[2]:02X}"
    except Exception:
        return DEFAULT_COLOR


def bake_watermark(png_bytes: bytes, opacity: int, tiled: bool = False) -> bytes:
    """Pre-composite a real transparent grayscale RGBA PNG for print engines.

    White/opaque backgrounds are converted to transparent so a JPG logo never
    leaves an ugly grey rectangle on white receipts; opacity is baked into the
    alpha channel (8-30%) so browser print dialogs and PDF engines cannot strip
    or misrender it.
    """
    if not 8 <= opacity <= 30:
        raise BrandingAssetError("INVALID_OPACITY", "Watermark opacity must be between 8 and 30")
    with Image.open(io.BytesIO(png_bytes)) as raw:
        rgba = raw.convert("RGBA")
        gray = ImageOps.grayscale(rgba.convert("RGB"))
        pixels = rgba.load()
        gpx = gray.load()
        for y in range(rgba.height):
            for x in range(rgba.width):
                r, g, b, a = pixels[x, y]
                lum = gpx[x, y]
                # Remove white/paper background from opaque uploads.
                if a > 200 and r > 232 and g > 232 and b > 232:
                    a = 0
                elif lum > 225:
                    a = int(a * (255 - lum) / 30)
                alpha = min(255, round(a * opacity / 100))
                pixels[x, y] = (lum, lum, lum, alpha)
        if tiled:
            rgba.thumbnail((420, 420), Image.Resampling.LANCZOS)
        out = io.BytesIO()
        rgba.save(out, format="PNG", optimize=True)
        return out.getvalue()


def brand_url(institution_id: str, asset: str, sha256: str | None) -> str | None:
    """Stable, non-expiring, cache-busted URL served by public_branding.py."""
    if not sha256:
        return None
    return f"/api/v1/public/branding/{institution_id}/{asset}?v={sha256[:12]}"


async def store_artifact(
    session: Any,
    *,
    png_bytes: bytes,
    file_name: str,
    kind: str,
    institution_id: str,
    actor_id: str,
) -> Any:
    try:
        return await ArtifactService.upload(
            session,
            data=png_bytes,
            file_name=file_name,
            mime_type="image/png",
            kind=kind,
            entity_type="institution_profile",
            owner_id=actor_id,
            institution_id=institution_id,
            actor_id=actor_id,
        )
    except ArtifactServiceError as exc:
        raise BrandingAssetError(exc.code, exc.message, exc.status_code) from exc


async def fetch_asset_bytes(storage_path: str | None) -> tuple[bytes, str] | None:
    """Read raw bytes from the storage adapter (no HTTP loopback, no URL expiry)."""
    if not storage_path:
        return None
    result = await download_from_r2(storage_path)
    if result is None:
        return None
    body, content_type = result
    data = body.read() if hasattr(body, "read") else bytes(body)
    return data, content_type


async def resolve_branding_bytes(session: Any, institution: Any) -> dict[str, Any]:
    """Load tenant logo & active watermark bytes directly from storage.

    Attached by callers to a detached Institution object so synchronous PDF/Excel
    exporters never make HTTP loopback calls or deal with expiring URLs.
    """
    from sqlalchemy import select

    from app.models.institution_setting import InstitutionSetting

    iid = institution.id
    row = (
        await session.execute(
            select(InstitutionSetting.value).where(
                InstitutionSetting.institution_id == iid,
                InstitutionSetting.scope_type == "institution",
                InstitutionSetting.key == "institution_logo_storage_path",
            )
        )
    ).scalar_one_or_none()
    logo_storage = row if isinstance(row, str) and row else None
    logo = await fetch_asset_bytes(logo_storage)
    mode = institution.watermark_mode
    watermark_storage = (
        institution.watermark_custom_storage_path if mode == "custom"
        else institution.watermark_auto_storage_path
    )
    watermark = await fetch_asset_bytes(watermark_storage) if mode not in ("off", "text") else None
    return {
        "logo_bytes": logo[0] if logo else None,
        "watermark_bytes": watermark[0] if watermark else None,
        "watermark_mode": mode,
        "watermark_apply_to": institution.watermark_apply_to or {},
    }
