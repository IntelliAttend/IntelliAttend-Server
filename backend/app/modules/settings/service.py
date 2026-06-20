import logging


logger = logging.getLogger(__name__)


class SettingService:
    COLLECTION = "configs"
    DOCUMENT_ID = "settings"

    @staticmethod
    async def get_settings() -> dict:
        return {}

    @staticmethod
    async def update_settings(data: dict, admin_uid: str) -> None:
        logger.info("Settings update requested by admin=%s: keys=%s", admin_uid, list(data.keys()))
