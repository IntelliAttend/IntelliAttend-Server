import logging


logger = logging.getLogger(__name__)


class SessionService:
    COLLECTION = "sessions"

    @staticmethod
    async def list_sessions(
        limit: int = 100,
        offset: int = 0,
        status_filter: str | None = None,
    ) -> list[dict]:
        return []

    @staticmethod
    async def list_active_sessions() -> list[dict]:
        return []
