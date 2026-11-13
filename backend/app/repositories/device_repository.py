"""
Device Repository — device trust verification.
"""

import logging

from sqlalchemy import select

from app.core.tenancy.repository import scope_select
from app.models.department import Device
from app.repositories.base_repository import BaseRepository

logger = logging.getLogger(__name__)


class DeviceRepository(BaseRepository[Device]):
    """Repository for device trust data."""

    model_class = Device

    async def get_by_user_and_device_id(self, user_id: str, device_id: str) -> Device | None:
        """Find a device by user ID and hardware device ID."""
        async with self.session_factory() as session:
            stmt = (
                scope_select(select(Device), Device)
                .where(Device.user_id == user_id)
                .where(Device.device_fingerprint == device_id)
                .where(Device.deleted_at.is_(None))
                .limit(1)
            )
            result = await session.execute(stmt)
            return result.scalar_one_or_none()  # type: ignore[no-any-return]

    async def get_by_user_and_fingerprint(self, user_id: str, fingerprint: str) -> Device | None:
        """Find a device by user ID and fingerprint hash."""
        async with self.session_factory() as session:
            stmt = (
                scope_select(select(Device), Device)
                .where(Device.user_id == user_id)
                .where(Device.device_fingerprint == fingerprint)
                .where(Device.deleted_at.is_(None))
                .limit(1)
            )
            result = await session.execute(stmt)
            return result.scalar_one_or_none()  # type: ignore[no-any-return]

    async def get_by_user_id(self, user_id: str) -> Device | None:
        """Get the user's single active registered device."""
        async with self.session_factory() as session:
            stmt = (
                scope_select(select(Device), Device)
                .where(Device.user_id == user_id)
                .where(Device.status == "active")
                .where(Device.deleted_at.is_(None))
                .limit(1)
            )
            result = await session.execute(stmt)
            return result.scalar_one_or_none()  # type: ignore[no-any-return]

    async def is_device_registered(self, user_id: str, device_id: str) -> bool:
        """Check if a device is registered (trusted or not)."""
        device = await self.get_by_user_and_device_id(user_id, device_id)
        return device is not None
