"""
Config Service - Manages Global and Per-Institution Configurations.
Enables SaaS-ification by removing hard-coded thresholds and durations.
"""

import logging
from typing import Any

from app.services.audit_service import AuditService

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
        raise NotImplementedError("PostgreSQL migration pending")

    @staticmethod
    async def update_institution_config(
        tenant_id: str, updates: dict[str, Any], actor_id: str
    ) -> bool:
        """
        Update configuration for a specific institution.
        """
        raise NotImplementedError("PostgreSQL migration pending")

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
        raise NotImplementedError("PostgreSQL migration pending")
