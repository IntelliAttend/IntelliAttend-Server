"""Public, unauthenticated streaming of promo poster images from R2.

Boards load posters via Flutter's Image.network which sends no auth headers, so
the R2 bucket stays private and this route proxies the object bytes.

Immutable cache headers are safe: every upload generates a fresh UUID key, so a
changed poster always has a brand-new URL that force-fetches from origin.
"""

import hashlib
import logging
import re

from fastapi import APIRouter, HTTPException, Query, Response
from fastapi.responses import StreamingResponse
from sqlalchemy import select

from app.core.database import get_session_factory
from app.core.tenancy.context import system_context
from app.services.branding_asset_service import fetch_asset_bytes
from app.services.storage.r2_client import download_from_r2

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/public/promo", tags=["Public: Promo Poster"])

# Institution IDs are slugs. Constrain them so this unauthenticated route can
# never be used to reach an object outside a tenant's own promo prefix.
_SAFE_INSTITUTION_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")


@router.get("/{institution_id}/{filename}")
async def get_promo_poster(institution_id: str, filename: str) -> Response:
    if not _SAFE_INSTITUTION_ID.fullmatch(institution_id):
        raise HTTPException(status_code=400, detail="Invalid institution")
    if not filename or "/" in filename or ".." in filename or "\\" in filename:
        raise HTTPException(status_code=400, detail="Invalid filename")

    storage_path = f"{institution_id}/promo/{filename}"
    result = await download_from_r2(storage_path)
    if result is None:
        raise HTTPException(status_code=404, detail="Poster not found")

    body, content_type = result
    return StreamingResponse(
        body,
        media_type=content_type,
        headers={
            "Cache-Control": "public, max-age=31536000, immutable",
            "Content-Disposition": "inline",
        },
    )


# ── Tenant branding assets (stable, cache-busted, no expiring URLs) ────────

branding_router = APIRouter(prefix="/public/branding", tags=["Public: Institution Branding"])


@branding_router.get("/{institution_id}/{asset}")
async def get_institution_branding_asset(
    institution_id: str,
    asset: str,
    v: str | None = Query(None, description="Cache-busting artifact sha256 prefix"),
) -> Response:
    if not _SAFE_INSTITUTION_ID.fullmatch(institution_id):
        raise HTTPException(status_code=400, detail="Invalid institution")
    if asset not in {"logo", "banner", "watermark"}:
        raise HTTPException(status_code=404, detail="Unknown branding asset")

    from app.models.institution import Institution
    from app.models.institution_setting import InstitutionSetting

    with system_context("public_branding"):
        factory = get_session_factory()
        async with factory() as session:
            inst = await session.get(Institution, institution_id)
            if inst is None:
                raise HTTPException(status_code=404, detail="Institution not found")
            if asset == "logo":
                row = (
                    await session.execute(
                        select(InstitutionSetting.value).where(
                            InstitutionSetting.institution_id == institution_id,
                            InstitutionSetting.scope_type == "institution",
                            InstitutionSetting.key == "institution_logo_storage_path",
                        )
                    )
                ).scalar_one_or_none()
                storage_path = row if isinstance(row, str) and row else None
            elif asset == "banner":
                storage_path = inst.institution_banner_storage_path
            else:
                if inst.watermark_mode in ("off", "text"):
                    raise HTTPException(status_code=404, detail="Watermark disabled")
                storage_path = (
                    inst.watermark_custom_storage_path if inst.watermark_mode == "custom"
                    else inst.watermark_auto_storage_path
                )

    result = await fetch_asset_bytes(storage_path)
    if result is None:
        raise HTTPException(status_code=404, detail="Branding asset not found")
    data, content_type = result
    etag = hashlib.sha256(data).hexdigest()[:16]
    return Response(
        content=data,
        media_type="image/png" if asset == "watermark" else (content_type or "image/png"),
        headers={
            "ETag": f'"{etag}"',
            "Cache-Control": "public, max-age=31536000, immutable" if v else "public, max-age=300",
            "Access-Control-Allow-Origin": "*",
            "Content-Disposition": "inline",
        },
    )
