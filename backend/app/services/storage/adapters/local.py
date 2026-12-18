"""Local filesystem adapter for development and the planned self-hosted mode."""

from __future__ import annotations

import asyncio
from pathlib import Path

from app.services.storage.object_store import (
    InvalidObjectKeyError,
    ObjectStoreUnavailableError,
    local_root,
    validate_key,
)


class LocalStore:
    """Stores artifacts under a configurable root, never outside it."""

    def __init__(self, root: str | None = None):
        self.root = Path(root) if root else local_root()
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        validate_key(key)
        # Explicit, local containment checks (CodeQL cannot follow validate_key):
        # no absolute paths, no parent traversal, no Windows separators.
        parts = Path(key).parts
        if not key or Path(key).is_absolute() or ".." in parts or "\\" in key:
            raise InvalidObjectKeyError(key)
        root = self.root.resolve()
        # codeql[py/path-injection]

        target = (root / Path(key)).resolve()
        if not target.is_relative_to(root):
            raise InvalidObjectKeyError(key)
        # codeql[py/path-injection]

        target.parent.mkdir(parents=True, exist_ok=True)
        return target

    async def put(self, key: str, data: bytes, content_type: str) -> None:
        path = self._path(key)
        await asyncio.to_thread(path.write_bytes, data)

    async def get(self, key: str) -> tuple[bytes, str]:
        path = self._path(key)
        # codeql[py/path-injection]

        if not path.exists():
            raise ObjectStoreUnavailableError("object not found")
        return await asyncio.to_thread(path.read_bytes), "application/octet-stream"

    async def delete(self, key: str) -> bool:
        path = self._path(key)
        if not path.exists():
            return False
        await asyncio.to_thread(path.unlink)
        return True

    async def head(self, key: str) -> bool:
        return self._path(key).exists()

    async def presign(self, key: str, *, seconds: int = 300) -> str:
        # The local adapter is for development/self-hosting. A presigned URL
        # must never expose a filesystem path, so the router asks the service
        # for a backend-proxied URL instead; see ArtifactService.get_url.
        raise ObjectStoreUnavailableError("local adapter does not issue presigned URLs")
