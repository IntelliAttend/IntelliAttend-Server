"""
Config Service - Manages Global and Per-Institution Configurations.
Enables SaaS-ification by removing hard-coded thresholds and durations.
"""

import logging
from typing import Any

from app.core.firebase import SERVER_TIMESTAMP, db
from app.services.monitoring.audit_service import AuditService

logger = logging.getLogger(__name__)


class ConfigService:
    """
    Service for managing Multi-Tenant Institutional Configurations.
    """

    COLLECTION_GLOBAL = "global_configs"
    GLOBAL_DOC = "system_settings"
    COLLECTION_TENANTS = "campuses"

    # Baseline defaults for any new institution
    DEFAULT_CONFIG = {
        "scheduling": {
            "window_pre_min": 5,  # Minutes before slot start
            "window_post_min": 60,  # Minutes after slot start
            "max_capacity_utilization": 1.15,  # 115% safety margin
            "device_registration_cooldown_hours": 48,  # Moved from constant
        },
        "sessions": {
            "qr_rotation_seconds": 5,
            "token_expiry_seconds": 7,
            "attendance_window_minutes": 10,
        },
        "security": {
            "enforce_device_binding": "LOG_ONLY",
            "allowed_domains": [],  # Empty means any domain
        },
    }

    @staticmethod
    async def get_institution_config(tenant_id: str) -> dict[str, Any]:
        """
        Fetches configuration for a specific institution.
        Falls back to global defaults if per-tenant config is missing.
        """
        # 1. Try fetching per-tenant config
        tenant_ref = (
            db.collection(ConfigService.COLLECTION_TENANTS)
            .document(tenant_id)
            .collection("configs")
            .document("settings")
        )
        doc = await tenant_ref.get()

        if doc.exists:
            # Merge tenant-specific values into defaults
            return ConfigService._deep_merge(ConfigService.DEFAULT_CONFIG, doc.to_dict())

        # 2. Fallback: Global Config (if exists) or Static Defaults
        global_ref = db.collection(ConfigService.COLLECTION_GLOBAL).document(
            ConfigService.GLOBAL_DOC
        )
        global_doc = await global_ref.get()

        if global_doc.exists:
            return ConfigService._deep_merge(ConfigService.DEFAULT_CONFIG, global_doc.to_dict())

        return ConfigService.DEFAULT_CONFIG

    @staticmethod
    async def update_institution_config(
        tenant_id: str, updates: dict[str, Any], actor_id: str
    ) -> bool:
        """
        Update configuration for a specific institution.
        """
        tenant_ref = (
            db.collection(ConfigService.COLLECTION_TENANTS)
            .document(tenant_id)
            .collection("configs")
            .document("settings")
        )

        updates["updated_at"] = SERVER_TIMESTAMP
        updates["updated_by"] = actor_id

        await tenant_ref.set(updates, merge=True)

        # Audit
        await AuditService.log_action(
            actor_id=actor_id,
            action_type="UPDATE_CONFIG",
            resource="INSTITUTION_CONFIG",
            resource_id=tenant_id,
            details=updates,
        )

        logger.info("⚙️ Institution Config Updated: %s by %s", tenant_id, actor_id)
        return True

    @staticmethod
    def _deep_merge(base: dict, overrides: dict) -> dict:
        """
        Recursively merges two dictionaries.
        """
        result = base.copy()
        for key, value in overrides.items():
            if key in result and isinstance(result[key], dict) and isinstance(value, dict):
                result[key] = ConfigService._deep_merge(result[key], value)
            else:
                result[key] = value
        return result

    @staticmethod
    async def resolve_tenant_id(email: str) -> str | None:
        """
        Resolves tenant_id based on email domain.
        Example: faculty@mrcet.ac.in -> 'mrcet'
        """
        domain = email.split("@")[-1]

        # Fix: FieldFilter needs to be imported before usage
        from google.cloud.firestore import FieldFilter

        # Query institutions (campuses) where domain is in allowed_domains
        query = (
            db.collection(ConfigService.COLLECTION_TENANTS)
            .where(filter=FieldFilter("allowed_domains", "array_contains", domain))
            .limit(1)
        )

        docs = [d async for d in query.stream()]
        if docs:
            return docs[0].id

        # Fallback: Check if the tenant_id matches the domain prefix (e.g. mrcet.ac.in -> mrcet)
        prefix = domain.split(".")[0]
        doc = await db.collection(ConfigService.COLLECTION_TENANTS).document(prefix).get()
        if doc.exists:
            return doc.id

        return None
