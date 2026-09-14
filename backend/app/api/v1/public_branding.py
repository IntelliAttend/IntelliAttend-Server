"""Public, unauthenticated streaming of promo poster images from R2.

Boards load posters via Flutter's Image.network which sends no auth headers, so
the R2 bucket stays private and this route proxies the object bytes.

Immutable cache headers are safe: every upload generates a fresh UUID key, so a
changed poster always has a brand-new URL that force-fetches from origin.
"""

import logging

from fastapi import APIRouter, HTTPException, Response
from fastapi.responses import StreamingResponse

from app.services.storage.r2_client import download_from_r2

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/public/promo", tags=["Public: Promo Poster"])


@router.get("/{institution_id}/{filename}")
async def get_promo_poster(institution_id: str, filename: str) -> Response:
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
