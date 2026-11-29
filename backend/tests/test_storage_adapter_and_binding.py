"""Adapter selection and cross-service artifact binding."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.core.config import settings
from app.services.storage.adapters.local import LocalStore
from app.services.storage.adapters.r2 import R2Store
from app.services.storage.object_store import get_object_store, reset_object_store


def test_adapter_is_selected_by_configuration():
    with patch.object(settings, "STORAGE_ADAPTER", "local"):
        reset_object_store()
        assert isinstance(get_object_store(), LocalStore)
    with patch.object(settings, "STORAGE_ADAPTER", "r2"):
        reset_object_store()
        assert isinstance(get_object_store(), R2Store)
    reset_object_store()


@pytest.mark.asyncio
async def test_bind_attachments_uses_scoped_service_and_commits():
    session = MagicMock()
    session.commit = AsyncMock()
    factory = MagicMock()
    factory.return_value.__aenter__ = AsyncMock(return_value=session)
    factory.return_value.__aexit__ = AsyncMock(return_value=False)

    from app.services.storage.artifact_binding import bind_attachments

    with (
        patch("app.core.database.get_session_factory", return_value=factory),
        patch(
            "app.services.storage.artifact_service.ArtifactService.bind",
            new=AsyncMock(),
        ) as bind,
    ):
        await bind_attachments(
            entity_type="fee_refund",
            entity_id="ref_1",
            artifact_ids=["art_1"],
            actor_id="u1",
        )

    bind.assert_awaited_once()
    assert bind.await_args.kwargs["entity_type"] == "fee_refund"
    assert bind.await_args.kwargs["entity_id"] == "ref_1"
    session.commit.assert_awaited_once()
