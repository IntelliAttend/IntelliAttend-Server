"""Board media uploads go through the artifact engine."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.modules.media_push.router import upload_media


@pytest.mark.asyncio
async def test_media_upload_uses_artifact_service_and_keeps_response_shape():
    artifact = SimpleNamespace(
        id="art_1", storage_path="t1/artifacts/media_push/unbound/art_1.mp4"
    )
    file = MagicMock()
    file.filename = "clip.mp4"
    file.content_type = "video/mp4"
    file.read = AsyncMock(return_value=b"video bytes")
    ctx = SimpleNamespace(user_id="u1", role="admin", institution_id="t1")

    with (
        patch("app.core.database.get_session_factory") as factory,
        patch(
            "app.services.storage.artifact_service.ArtifactService.upload",
            new=AsyncMock(return_value=artifact),
        ) as upload,
        patch(
            "app.services.storage.artifact_service.ArtifactService.get_url",
            new=AsyncMock(return_value={"url": "https://signed", "expires_in": 604800}),
        ) as get_url,
    ):
        factory.return_value.__aenter__ = AsyncMock()
        factory.return_value.__aexit__ = AsyncMock(return_value=False)
        result = await upload_media(file=file, ctx=ctx)

    assert result == {
        "url": "https://signed",
        "storage_path": artifact.storage_path,
        "media_type": "video",
        "filename": "clip.mp4",
        "size_bytes": len(b"video bytes"),
    }
    assert upload.await_args.kwargs["kind"] == "media_push"
    assert upload.await_args.kwargs["owner_id"] == "u1"
    get_url.assert_awaited_once()
