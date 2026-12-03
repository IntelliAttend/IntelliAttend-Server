"""Storage tenant-isolation regressions.

The R2 helpers are shared by several upload surfaces. These tests pin the
tenant boundary so a future "quick fix" cannot silently write into another
tenant's prefix again.
"""

import inspect
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

from app.api.v1.admin_config import _validate_board_ids, set_promo_poster
from app.api.v1.public_branding import get_promo_poster
from app.services.storage.r2_client import _build_storage_path


def test_media_scope_stays_inside_the_tenant_prefix():
    path = _build_storage_path("mrcet_001", "media", None, "abc123", ".mp4")
    assert path == "mrcet_001/media/abc123.mp4"
    assert "None" not in path
    assert "faculty_private" not in path


def test_promo_upload_cannot_take_a_tenant_from_the_request_body():
    assert "institution_id" not in inspect.signature(set_promo_poster).parameters


@pytest.mark.parametrize("institution_id", ["../other", "a/b", "a..b", "", "x" * 129])
async def test_public_promo_rejects_unsafe_institution_ids(institution_id):
    with pytest.raises(HTTPException) as exc:
        await get_promo_poster(institution_id, "poster.jpg")
    assert exc.value.status_code == 400


@pytest.mark.asyncio
async def test_board_ids_are_checked_against_the_callers_tenant():
    session = MagicMock()
    session.execute = AsyncMock(
        return_value=MagicMock(scalars=lambda: MagicMock(all=lambda: ["own-board"]))
    )
    factory = MagicMock()
    factory.return_value.__aenter__ = AsyncMock(return_value=session)
    factory.return_value.__aexit__ = AsyncMock(return_value=False)

    with (
        patch("app.core.database.get_session_factory", return_value=factory),
        patch("app.api.v1.admin_config.scope_select", side_effect=lambda stmt, _model: stmt),
    ):
        await _validate_board_ids("mrcet_001", ["own-board"])
        with pytest.raises(HTTPException) as exc:
            await _validate_board_ids("mrcet_001", ["foreign-board"])
    assert exc.value.status_code == 403
    assert exc.value.detail["error_code"] == "TENANT_MISMATCH"
