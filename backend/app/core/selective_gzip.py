import logging

from fastapi.middleware.gzip import GZipMiddleware
from starlette.types import ASGIApp, Receive, Scope, Send

logger = logging.getLogger("selective_gzip")


class SelectiveGZipMiddleware:
    def __init__(self, app: ASGIApp, minimum_size: int = 500, skip_paths: set | None = None):
        self.app = app
        self.skip_paths = skip_paths or set()
        self._gzip = GZipMiddleware(app, minimum_size=minimum_size)

    async def __call__(self, scope: Scope, receive: Receive, send: Send):
        if scope["type"] == "http":
            path = scope.get("path", "")
            should_skip = any(path.startswith(p) for p in self.skip_paths)
            logger.info("path=%s skip_paths=%s should_skip=%s", path, self.skip_paths, should_skip)
            if should_skip:
                await self.app(scope, receive, send)
                return
        await self._gzip(scope, receive, send)
