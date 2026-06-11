import logging

from app.core.firebase import SERVER_TIMESTAMP, db

logger = logging.getLogger(__name__)


class SettingService:
    COLLECTION = "configs"
    DOCUMENT_ID = "settings"

    @staticmethod
    async def get_settings() -> dict:
        doc_ref = db.collection(SettingService.COLLECTION).document(SettingService.DOCUMENT_ID)
        doc = await doc_ref.get()
        if not doc.exists:
            return {}
        return doc.to_dict() or {}

    @staticmethod
    async def update_settings(data: dict, admin_uid: str) -> None:
        data["updated_by"] = admin_uid
        data["updated_at"] = SERVER_TIMESTAMP
        doc_ref = db.collection(SettingService.COLLECTION).document(SettingService.DOCUMENT_ID)
        await doc_ref.set(data, merge=True)
        logger.info("Settings updated by admin=%s: keys=%s", admin_uid, list(data.keys()))
