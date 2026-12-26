"""Provider-agnostic object storage boundary.

Only adapters import a storage SDK. Application code receives an
``ObjectStore`` and never sees an R2 credential or builds a provider URL.
Keys are validated here so a tenant prefix can never be escaped.
"""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Protocol, runtime_checkable

from app.core.config import settings


class ObjectStoreUnavailableError(RuntimeError):
    """Raised when the configured provider cannot serve a request."""


class InvalidObjectKeyError(ValueError):
    """Raised when a key is not a safe, relative object key."""


def validate_key(key: str) -> str:
    """Accept only relative, single-spaced, traversal-free object keys."""
    if not key or key.startswith("/") or "\\" in key or "\x00" in key:
        raise InvalidObjectKeyError(key)
    parts = key.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise InvalidObjectKeyError(key)
    return key


@runtime_checkable
class ObjectStore(Protocol):
    """The four operations the artifact engine needs, plus a health probe."""

    async def put(self, key: str, data: bytes, content_type: str) -> None: ...

    async def get(self, key: str) -> tuple[bytes, str]: ...

    async def delete(self, key: str) -> bool: ...

    async def head(self, key: str) -> bool: ...

    async def presign(self, key: str, *, seconds: int = 300) -> str: ...


def local_root() -> Path:
    configured = settings.STORAGE_LOCAL_PATH.strip()
    return Path(configured) if configured else Path(tempfile.gettempdir()) / "intelliattend-artifacts"


_store: ObjectStore | None = None


def get_object_store() -> ObjectStore:
    """Return the configured adapter. Selection is config, never a code branch."""
    global _store
    if _store is not None:
        return _store
    adapter = settings.STORAGE_ADAPTER.strip().lower()
    if adapter == "r2":
        from app.services.storage.adapters.r2 import R2Store

        _store = R2Store()
    elif adapter == "local":
        from app.services.storage.adapters.local import LocalStore

        _store = LocalStore()
    else:
        raise RuntimeError(f"Unknown STORAGE_ADAPTER {adapter!r}; expected 'r2' or 'local'")
    return _store


def reset_object_store() -> None:
    """Drop the cached adapter. Used by tests and after a config change."""
    global _store
    _store = None
