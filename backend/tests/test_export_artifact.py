"""Rendered reports can be saved as TTL-bound artifacts."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.core.tenancy.artifact_policy import policy_for
from app.modules.reporting.router import export_report_artifact


@pytest.mark.asyncio
async def test_export_is_stored_as_a_report_artifact():
    artifact = SimpleNamespace(id="art_1")
    ctx = SimpleNamespace(user_id="u1", role="admin")

    with (
        patch(
            "app.modules.reporting.router.ReportEngine.render",
            new=AsyncMock(return_value=(b"a,b\n1,2\n", "text/csv")),
        ),
        patch(
            "app.services.storage.artifact_service.ArtifactService.upload",
            new=AsyncMock(return_value=artifact),
        ) as upload,
        patch(
            "app.services.storage.artifact_service.ArtifactService.get_url",
            new=AsyncMock(return_value={"url": "https://signed", "expires_in": 300}),
        ),
        patch("app.modules.reporting.router.get_session_factory") as factory,
    ):
        factory.return_value.__aenter__ = AsyncMock()
        factory.return_value.__aexit__ = AsyncMock(return_value=False)
        result = await export_report_artifact(code="attendance.summary", fmt="csv", ctx=ctx)

    assert result["artifact_id"] == "art_1"
    assert result["filename"] == "attendance_summary.csv"
    assert result["url"] == "https://signed"
    assert upload.await_args.kwargs["kind"] == "report_export"
    assert upload.await_args.kwargs["file_name"] == "attendance_summary.csv"


def test_report_exports_expire():
    assert policy_for("report_export").ttl_days == 30
