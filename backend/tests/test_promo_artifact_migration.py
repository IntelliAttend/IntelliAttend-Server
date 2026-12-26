"""Promo posters now use the artifact engine while keeping the board URL contract."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.api.v1.admin_config import PROMO_FLAG_STORAGE, PROMO_FLAG_URL, set_promo_poster
from app.core.tenancy.artifact_policy import build_storage_path


class FakeRequest:
    base_url = "https://api.test/"


def test_promo_key_shape_still_matches_public_proxy():
    path = build_storage_path("mrcet_001", "promo", None, "art_123", ".jpg")
    assert path == "mrcet_001/promo/art_123.jpg"


@pytest.mark.asyncio
async def test_promo_upload_uses_artifact_service_and_preserves_flags():
    artifact = SimpleNamespace(id="art_1", storage_path="t1/promo/art_1.jpg", sha256="abc")
    file = MagicMock()
    file.filename = "poster.jpg"
    file.content_type = "image/jpeg"
    file.read = AsyncMock(return_value=b"image bytes")
    ctx = SimpleNamespace(institution_id="t1", user_id="u1")

    with (
        patch("app.core.database.get_session_factory") as factory,
        patch(
            "app.services.storage.artifact_service.ArtifactService.upload",
            new=AsyncMock(return_value=artifact),
        ) as upload,
        patch(
            "app.api.v1.admin_config.BoardConfigService.get_institution_flags",
            new=AsyncMock(return_value={}),
        ),
        patch(
            "app.api.v1.admin_config.BoardConfigService.set_flags", new=AsyncMock()
        ),
    ):
        factory.return_value.__aenter__ = AsyncMock()
        factory.return_value.__aexit__ = AsyncMock(return_value=False)
        result = await set_promo_poster(
            request=FakeRequest(),
            file=file,
            start_date=None,
            end_date=None,
            board_ids=None,
            ctx=ctx,
        )

    assert upload.await_args.kwargs["kind"] == "promo"
    assert upload.await_args.kwargs["owner_id"] == "u1"
    assert result["promo_poster_url"].startswith("https://api.test/api/v1/public/promo/t1/")
    assert result["status"] == "ok"
