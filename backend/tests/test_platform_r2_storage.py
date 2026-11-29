"""Platform R2 storage surface — unit tests.

Covers the operator-facing helpers and the platform route wiring. The R2
client is always patched: no test here touches a real bucket or credentials.
"""

from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

from app.modules.platform import service
from app.modules.platform.router import (
    r2_storage_objects,
    r2_storage_presigned,
    r2_storage_status,
)


class _AwsFailureError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.response = {"Error": {"Code": code, "Message": message}}


class _Ctx:
    user_id = "op_1"
    email = "ops@example.test"
    role = "super_admin"
    institution_id = None


@pytest.mark.asyncio
async def test_r2_status_unconfigured_never_exposes_settings():
    from app.services.storage.r2_client import r2_status

    with patch("app.services.storage.r2_client.get_r2_client", return_value=None):
        result = await r2_status()

    assert result["configured"] is False
    assert result["status"] == "unconfigured"
    assert result["error_code"] is None
    assert set(result) == {"configured", "bucket", "status", "error_code", "checked_at"}


@pytest.mark.asyncio
async def test_r2_status_ok_when_bucket_reachable():
    from app.services.storage.r2_client import r2_status

    client = MagicMock()
    with patch("app.services.storage.r2_client.get_r2_client", return_value=client):
        result = await r2_status()

    client.head_bucket.assert_called_once_with(Bucket="intelliattend-assets")
    assert result["configured"] is True
    assert result["status"] == "ok"


@pytest.mark.asyncio
async def test_r2_status_reports_sanitized_error_code():
    from app.services.storage.r2_client import r2_status

    client = MagicMock()
    # The boto3 message embeds the endpoint/account id. It must not leak to the UI.
    client.head_bucket.side_effect = _AwsFailureError(
        "AccessDenied", "https://123456789012.r2.cloudflarestorage.com secret-key-leak"
    )
    with patch("app.services.storage.r2_client.get_r2_client", return_value=client):
        result = await r2_status()

    assert result["status"] == "error"
    assert result["error_code"] == "AccessDenied"
    assert "secret-key-leak" not in str(result)
    assert "123456789012" not in str(result)


@pytest.mark.asyncio
async def test_list_r2_objects_maps_objects_and_pagination():
    from app.services.storage.r2_client import list_r2_objects

    client = MagicMock()
    client.list_objects_v2.return_value = {
        "Contents": [
            {
                "Key": "mrcet_001/promo/a.jpg",
                "Size": 12,
                "LastModified": datetime(2026, 1, 2, 3, 4, tzinfo=UTC),
                "ETag": '"abc"',
            },
            {"Key": "mrcet_001/resources/x.pdf", "Size": 34},
        ],
        "IsTruncated": True,
        "NextContinuationToken": "page-2",
    }

    with patch("app.services.storage.r2_client.get_r2_client", return_value=client):
        result = await list_r2_objects(prefix="mrcet_001/", max_keys=25, continuation_token="page-1")

    client.list_objects_v2.assert_called_once_with(
        Bucket="intelliattend-assets",
        MaxKeys=25,
        Prefix="mrcet_001/",
        ContinuationToken="page-1",
    )
    assert result["available"] is True
    assert result["truncated"] is True
    assert result["next_token"] == "page-2"
    assert result["items"][0] == {
        "key": "mrcet_001/promo/a.jpg",
        "size": 12,
        "last_modified": "2026-01-02T03:04:00+00:00",
        "etag": '"abc"',
    }
    assert result["items"][1]["last_modified"] is None


@pytest.mark.asyncio
async def test_list_r2_objects_degrades_to_envelope():
    from app.services.storage.r2_client import list_r2_objects

    with patch("app.services.storage.r2_client.get_r2_client", return_value=None):
        result = await list_r2_objects()

    assert result["available"] is False
    assert result["items"] == []
    assert result["next_token"] is None

    client = MagicMock()
    client.list_objects_v2.side_effect = _AwsFailureError("SlowDown", "throttled")
    with patch("app.services.storage.r2_client.get_r2_client", return_value=client):
        result = await list_r2_objects()

    assert result["available"] is False
    assert result["error_code"] == "SlowDown"


@pytest.mark.parametrize(
    "route",
    (r2_storage_status, r2_storage_objects, r2_storage_presigned),
)
@pytest.mark.asyncio
async def test_storage_routes_reject_non_platform_operators(route):
    kwargs = {"ctx": _Ctx()}
    if route is r2_storage_presigned:
        kwargs["key"] = "mrcet_001/promo/a.jpg"
    with patch.object(service, "require_super_admin", side_effect=HTTPException(status_code=403)):
        with pytest.raises(HTTPException) as exc:
            await route(**kwargs)
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_presigned_route_audits_and_returns_short_lived_url():
    with patch.object(service, "require_super_admin", return_value=None):
        with patch(
            "app.services.storage.r2_client.generate_presigned_url",
            new=AsyncMock(return_value="https://example.test/signed"),
        ) as signed:
            with patch.object(service, "record_audit", new=AsyncMock()) as audit:
                with patch("app.modules.platform.router.get_session_factory") as factory:
                    factory.return_value.return_value.__aenter__ = AsyncMock()
                    factory.return_value.return_value.__aexit__ = AsyncMock()
                    result = await r2_storage_presigned(
                        key="mrcet_001/promo/a.jpg", expires_in=300, ctx=_Ctx()
                    )

    signed.assert_awaited_once_with("mrcet_001/promo/a.jpg", expires_in=300)
    assert result["url"] == "https://example.test/signed"
    assert audit.await_args.kwargs["action"] == "R2_PRESIGNED_URL"
    assert audit.await_args.kwargs["institution_id"] is None
