"""Unit tests for the promo poster (branding) feature.

Covers the R2 storage path helpers, public URL building, and flag key contract
that the SmartBoard client consumes. DB-dependent flows are exercised via
mocking (see test_update_flow.py for the same pattern).
"""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.api.v1.admin_config import (
    PROMO_FLAG_END,
    PROMO_FLAG_START,
    PROMO_FLAG_STORAGE,
    PROMO_FLAG_URL,
    _promo_public_url,
)
from app.services.storage.r2_client import (
    _build_storage_path,
    _guess_mime,
    download_from_r2,
)


class FakeRequest:
    def __init__(self, base_url: str):
        self._base_url = base_url

    @property
    def base_url(self) -> str:
        return self._base_url


def test_promo_storage_path_uses_promo_scope():
    path = _build_storage_path("mrcet_001", "promo", None, "abc123", ".jpg")
    assert path == "mrcet_001/promo/abc123.jpg"


def test_promo_storage_path_respects_uploaded_extension():
    # Extension is lowercased upstream by _parse_ext; here it flows through as-is.
    path = _build_storage_path("inst2", "promo", None, "xyz", ".WEBP")
    assert path == "inst2/promo/xyz.WEBP"


def test_image_mime_types_mapped():
    assert _guess_mime(".jpg") == "image/jpeg"
    assert _guess_mime(".jpeg") == "image/jpeg"
    assert _guess_mime(".png") == "image/png"
    assert _guess_mime(".webp") == "image/webp"


def test_promo_flag_key_constants_match_smartboard_contract():
    # These must match PromoPoster in the SmartBoard remote_config.dart model.
    assert PROMO_FLAG_URL == "promo_poster_url"
    assert PROMO_FLAG_START == "promo_poster_start_date"
    assert PROMO_FLAG_END == "promo_poster_end_date"
    assert PROMO_FLAG_STORAGE == "promo_poster_storage_path"


@pytest.mark.parametrize(
    ("public_base", "request_base", "expected"),
    [
        (
            "https://api.intelliattend.app",
            "https://ignored.local/",
            "https://api.intelliattend.app/api/v1/public/promo/mrcet_001/abc123.jpg",
        ),
        (
            "",
            "https://api.local:8000/",
            "https://api.local:8000/api/v1/public/promo/mrcet_001/abc123.jpg",
        ),
    ],
)
def test_promo_public_url_build(public_base, request_base, expected):
    storage_path = "mrcet_001/promo/abc123.jpg"
    with patch("app.api.v1.admin_config.settings") as mock_settings:
        mock_settings.PUBLIC_BASE_URL = public_base
        assert _promo_public_url(FakeRequest(request_base), "mrcet_001", storage_path) == expected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "storage_path",
    [
        "mrcet_001/promo/poster.png",
        "inst2/promo/banner.webp",
        "mrcet_001/promo/festival.jpg",
    ],
)
async def test_download_from_r2_calls_get_object_with_storage_path(storage_path):
    body = object()
    fake_client = MagicMock()
    fake_client.get_object.return_value = {"Body": body, "ContentType": "image/jpeg"}

    with patch(
        "app.services.storage.r2_client.get_r2_client", return_value=fake_client
    ):
        from app.services.storage.r2_client import download_from_r2

        result = await download_from_r2(storage_path)

    fake_client.get_object.assert_called_once_with(
        Bucket="intelliattend-assets", Key=storage_path
    )
    assert result == (body, "image/jpeg")


@pytest.mark.asyncio
async def test_download_from_r2_returns_none_when_missing():
    fake_client = MagicMock()
    fake_client.get_object.side_effect = Exception("NoSuchKey")

    with patch(
        "app.services.storage.r2_client.get_r2_client", return_value=fake_client
    ):
        from app.services.storage.r2_client import download_from_r2

        assert await download_from_r2("mrcet_001/promo/nope.jpg") is None


@pytest.mark.asyncio
async def test_download_from_r2_returns_none_without_r2_client():
    with patch("app.services.storage.r2_client.get_r2_client", return_value=None):
        assert await download_from_r2("mrcet_001/promo/nope.jpg") is None