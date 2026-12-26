"""Public, unauthenticated streaming of promo poster images from R2.

Boards load posters via Flutter's Image.network which sends no auth headers, so
the R2 bucket stays private and this route proxies the object bytes.

Immutable cache headers are safe: every upload generates a fresh UUID key, so a
changed poster always has a brand-new URL that force-fetches from origin.
"""

import logging
import re

from fastapi import APIRouter, HTTPException, Response
from fastapi.responses import StreamingResponse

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
