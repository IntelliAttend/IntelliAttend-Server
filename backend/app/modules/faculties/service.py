import logging


logger = logging.getLogger(__name__)


class FacultyService:
    COLLECTION = "users"

    @staticmethod
    async def list_faculties(
        limit: int = 100,
        offset: int = 0,
        department: str | None = None,
    ) -> list[dict]:
        return []
