#!/usr/bin/env python3
"""Live Cloudflare R2 verification for a deployed environment.

Run inside the API container so it uses the same environment the service uses:

    python scripts/verify_r2_storage.py --expect-environment staging

It proves the configured store is R2 (never the local adapter) and performs a
full round-trip through the R2 adapter: put -> head -> get -> presigned GET ->
delete -> head(absent). Credentials, account ids and signed URLs are never
printed. Exits non-zero on any failure.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import urllib.error
import urllib.request
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.core.config import settings
from app.services.storage.adapters.r2 import R2Store
from app.services.storage.object_store import ObjectStore, get_object_store

Fetch = Callable[[str], Awaitable[bytes]]

R2_SETTING_NAMES = (
    "R2_ACCOUNT_ID",
    "R2_ACCESS_KEY_ID",
    "R2_SECRET_ACCESS_KEY",
    "R2_BUCKET_NAME",
)


class VerificationError(RuntimeError):
    """A failed R2 check with a safe, secret-free message."""


def assert_r2_environment(config, expected_environment: str) -> None:
    """Fail closed unless the process is configured for R2 in the expected env."""
    environment = str(config.ENVIRONMENT).strip().lower()
    expected = expected_environment.strip().lower()
    if environment != expected:
        raise VerificationError(
            f"environment mismatch: expected {expected}, got {environment}"
        )
    adapter = str(config.STORAGE_ADAPTER).strip().lower()
    if adapter != "r2":
        raise VerificationError(
            f"storage adapter must be 'r2', got {adapter!r} "
            "(local fallback is not allowed)"
        )
    missing = [
        name
        for name in R2_SETTING_NAMES
        if not str(getattr(config, name, "")).strip()
    ]
    if missing:
        raise VerificationError(
            "missing required R2 settings: " + ", ".join(missing)
        )


async def _fetch_presigned(url: str) -> bytes:
    """Fetch a presigned URL, turning network errors into safe messages."""

    def _sync_get() -> bytes:
        try:
            with urllib.request.urlopen(url, timeout=30) as response:  # noqa: S310
                if response.status != 200:
                    raise VerificationError(
                        f"presigned GET returned HTTP {response.status}"
                    )
                return response.read()
        except VerificationError:
            raise
        except urllib.error.HTTPError as exc:
            raise VerificationError(
                f"presigned GET returned HTTP {exc.code}"
            ) from None
        except Exception:
            # Never echo URL/host: presigned URLs contain credentials.
            raise VerificationError("presigned GET request failed") from None

    return await asyncio.to_thread(_sync_get)


async def verify_object_store(
    store: ObjectStore,
    *,
    fetch: Fetch = _fetch_presigned,
    key_prefix: str = "__healthcheck__",
) -> list[str]:
    """Round-trip an object through the store and always clean it up."""
    prefix = key_prefix.strip("/")
    key = f"{prefix}/{uuid.uuid4()}.txt"
    payload = f"intelliattend-r2-verification-{uuid.uuid4()}".encode()
    checks: list[str] = []
    deleted = False
    try:
        await store.put(key, payload, "text/plain")
        checks.append("put")
        if not await store.head(key):
            raise VerificationError("object not found after put")
        checks.append("head")
        got, _ = await store.get(key)
        if got != payload:
            raise VerificationError("GET returned different bytes than uploaded")
        checks.append("get")
        url = await store.presign(key, seconds=60)
        if not url.lower().startswith("https://"):
            raise VerificationError("presigned URL is not https")
        got = await fetch(url)
        if got != payload:
            raise VerificationError(
                "presigned GET returned different bytes than uploaded"
            )
        checks.append("presigned_get")
    finally:
        try:
            deleted = await store.delete(key)
        except Exception:
            deleted = False
    if not deleted:
        raise VerificationError("delete failed")
    checks.append("delete")
    if await store.head(key):
        raise VerificationError("object still exists after delete")
    checks.append("head_absent")
    return checks


def _safe_error(exc: BaseException) -> str:
    """Summarize an exception without leaking credentials or account ids."""
    if isinstance(exc, VerificationError):
        return str(exc)
    cause = exc.__cause__ or exc
    response = getattr(cause, "response", None)
    if isinstance(response, dict):
        error = response.get("Error")
        if isinstance(error, dict) and error.get("Code"):
            return f"{type(exc).__name__} ({error['Code']})"
    return type(exc).__name__


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--expect-environment",
        required=True,
        help="Environment this process must be configured for (e.g. staging)",
    )
    args = parser.parse_args(argv)
    try:
        assert_r2_environment(settings, args.expect_environment)
        store = get_object_store()
        if not isinstance(store, R2Store):
            raise VerificationError(
                f"object store resolved to {type(store).__name__}, expected R2Store"
            )
        checks = asyncio.run(verify_object_store(store))
    except Exception as exc:
        print(f"R2 VERIFICATION FAILED: {_safe_error(exc)}", file=sys.stderr)
        return 1

    environment = settings.ENVIRONMENT.strip().lower()
    bucket = settings.R2_BUCKET_NAME.strip()
    print(
        f"R2 VERIFICATION PASSED: env={environment} bucket={bucket} "
        f"checks={','.join(checks)}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
