"""Tests for the live R2 verification script (no network, fake object store)."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "verify_r2_storage.py"
spec = importlib.util.spec_from_file_location("verify_r2_storage", SCRIPT)
verify = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(verify)


class FakeStore:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.delete_result = True

    async def put(self, key: str, data: bytes, content_type: str) -> None:
        self.objects[key] = data

    async def get(self, key: str) -> tuple[bytes, str]:
        return self.objects[key], "text/plain"

    async def head(self, key: str) -> bool:
        return key in self.objects

    async def delete(self, key: str) -> bool:
        self.objects.pop(key, None)
        return self.delete_result

    async def presign(self, key: str, *, seconds: int = 300) -> str:
        return f"https://r2.example.test/{key}?X-Amz-Signature=secret"


class MismatchGetStore(FakeStore):
    async def get(self, key: str) -> tuple[bytes, str]:
        return b"wrong bytes", "text/plain"


class HttpPresignStore(FakeStore):
    async def presign(self, key: str, *, seconds: int = 300) -> str:
        return f"http://r2.example.test/{key}"


class FailingDeleteStore(FakeStore):
    def __init__(self) -> None:
        super().__init__()
        self.delete_result = False


async def _fake_fetch(store: FakeStore, url: str) -> bytes:
    key = url.split("?", 1)[0].removeprefix("https://r2.example.test/")
    return store.objects[key]


@pytest.mark.asyncio
async def test_round_trip_passes_and_cleans_up():
    store = FakeStore()

    checks = await verify.verify_object_store(
        store, fetch=lambda url: _fake_fetch(store, url)
    )

    assert checks == [
        "put",
        "head",
        "get",
        "presigned_get",
        "delete",
        "head_absent",
    ]
    assert store.objects == {}


@pytest.mark.asyncio
async def test_mismatched_get_fails_and_still_deletes():
    store = MismatchGetStore()

    with pytest.raises(verify.VerificationError, match="different bytes"):
        await verify.verify_object_store(
            store, fetch=lambda url: _fake_fetch(store, url)
        )

    assert store.objects == {}


@pytest.mark.asyncio
async def test_presigned_url_must_be_https_and_cleans_up():
    store = HttpPresignStore()

    with pytest.raises(verify.VerificationError, match="not https"):
        await verify.verify_object_store(
            store, fetch=lambda url: _fake_fetch(store, url)
        )

    assert store.objects == {}


@pytest.mark.asyncio
async def test_failed_delete_is_reported():
    store = FailingDeleteStore()

    with pytest.raises(verify.VerificationError, match="delete failed"):
        await verify.verify_object_store(
            store, fetch=lambda url: _fake_fetch(store, url)
        )


def _config(**overrides):
    base = {
        "ENVIRONMENT": "staging",
        "STORAGE_ADAPTER": "r2",
        "R2_ACCOUNT_ID": "acct",
        "R2_ACCESS_KEY_ID": "key",
        "R2_SECRET_ACCESS_KEY": "secret",
        "R2_BUCKET_NAME": "intelliattend-staging-assets",
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def test_assert_r2_environment_accepts_complete_staging_config():
    verify.assert_r2_environment(_config(), "staging")


def test_assert_r2_environment_rejects_wrong_environment():
    with pytest.raises(verify.VerificationError, match="environment mismatch"):
        verify.assert_r2_environment(_config(ENVIRONMENT="production"), "staging")


def test_assert_r2_environment_rejects_local_adapter():
    with pytest.raises(verify.VerificationError, match="local fallback"):
        verify.assert_r2_environment(
            _config(STORAGE_ADAPTER="local"), "staging"
        )


def test_assert_r2_environment_lists_missing_settings():
    with pytest.raises(verify.VerificationError) as exc:
        verify.assert_r2_environment(
            _config(R2_SECRET_ACCESS_KEY="", R2_BUCKET_NAME=""), "staging"
        )
    assert "R2_SECRET_ACCESS_KEY" in str(exc.value)
    assert "R2_BUCKET_NAME" in str(exc.value)


def test_safe_error_does_not_leak_aws_message_or_endpoint():
    class AwsFailureError(Exception):
        response = {
            "Error": {
                "Code": "AccessDenied",
                "Message": "https://123456789.r2.cloudflarestorage.com secret",
            }
        }

    message = verify._safe_error(AwsFailureError())
    assert message == "AwsFailureError (AccessDenied)"
    assert "secret" not in message
    assert "123456789" not in message
