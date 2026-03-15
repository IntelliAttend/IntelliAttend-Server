import logging
from typing import Any

from app.core.firebase import SERVER_TIMESTAMP, db
from app.services.audit_service import AuditService

logger = logging.getLogger(__name__)

class ConfigService:
    """
    Service for managing Global System Configurations.
    """
    COLLECTION_CONFIGS = "global_configs"
    MAIN_CONFIG_DOC = "system_settings"

    DEFAULT_CONFIG = {
        "qr_rotation_seconds": 5,
        "attendance_window_minutes": 10,
        "gps_radius_meters": 50,
        "ble_rssi_threshold": -90,
        "wifi_trust_strictness": "high",  # high, medium, low
        "fraud_detection_enabled": True,
        "maintenance_mode": False
    }

    @staticmethod
    async def get_global_config() -> dict[str, Any]:
        """
        Get the current global configuration.
        """
        doc_ref = db.collection(ConfigService.COLLECTION_CONFIGS).document(ConfigService.MAIN_CONFIG_DOC)
        doc = await doc_ref.get()

        if doc.exists:
            return {**ConfigService.DEFAULT_CONFIG, **doc.to_dict()}
        else:
            # Initialize with defaults if it doesn't exist
            logger.info("Initializing global configs with defaults")
            await doc_ref.set(ConfigService.DEFAULT_CONFIG)
            return ConfigService.DEFAULT_CONFIG

    @staticmethod
    async def update_config(updates: dict[str, Any], actor_id: str) -> dict[str, Any]:
        """
        Update global configuration.
        """
        # Validate allowed keys
        allowed_keys = ConfigService.DEFAULT_CONFIG.keys()
        filtered_updates = {k: v for k, v in updates.items() if k in allowed_keys}

        if not filtered_updates:
            return await ConfigService.get_global_config()

        doc_ref = db.collection(ConfigService.COLLECTION_CONFIGS).document(ConfigService.MAIN_CONFIG_DOC)

        # Get old config for diff
        old_config = (await ConfigService.get_global_config())

        # Update
        filtered_updates["updated_at"] = SERVER_TIMESTAMP
        filtered_updates["last_updated_by"] = actor_id
        await doc_ref.set(filtered_updates, merge=True)

        # Audit
        await AuditService.log_action(
            actor_id=actor_id,
            action_type="UPDATE",
            resource="GLOBAL_CONFIG",
            resource_id="system_settings",
            details={
                "changes": filtered_updates,
                "previous": {k: old_config.get(k) for k in filtered_updates.keys()}
            }
        )

        logger.info(f"Global config updated by {actor_id}: {filtered_updates}")
        return await ConfigService.get_global_config()

