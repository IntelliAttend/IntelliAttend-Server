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
        # Containment guard CodeQL recognises: normalise with realpath, then
        # require the result to stay inside the trusted root.
        import os

        root = os.path.realpath(str(self.root))
        # CodeQL's documented sanitisation: normalise, then verify containment.
        fullpath = os.path.normpath(os.path.join(root, key))
        if not fullpath.startswith(root):
            raise InvalidObjectKeyError(key)
        os.makedirs(os.path.dirname(fullpath), exist_ok=True)
        return Path(fullpath)

    def _exists(self, key: str) -> bool:
        import os

        root = os.path.realpath(str(self.root))
        fullpath = os.path.normpath(os.path.join(root, key))
        if not fullpath.startswith(root):
            return False
        return os.path.exists(fullpath)

    async def put(self, key: str, data: bytes, content_type: str) -> None:
        path = self._path(key)
        await asyncio.to_thread(path.write_bytes, data)

    async def get(self, key: str) -> tuple[bytes, str]:
        path = self._path(key)
        if not self._exists(key):
            raise ObjectStoreUnavailableError("object not found")
        return await asyncio.to_thread(path.read_bytes), "application/octet-stream"

    async def delete(self, key: str) -> bool:
        path = self._path(key)
        if not self._exists(key):
            return False
        await asyncio.to_thread(path.unlink)
        return True

    async def head(self, key: str) -> bool:
        return self._exists(key)

    async def presign(self, key: str, *, seconds: int = 300) -> str:
        # The local adapter is for development/self-hosting. A presigned URL
        # must never expose a filesystem path, so the router asks the service
        # for a backend-proxied URL instead; see ArtifactService.get_url.
        raise ObjectStoreUnavailableError("local adapter does not issue presigned URLs")
