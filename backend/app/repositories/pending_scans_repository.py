"""
Pending Scans Repository - Handles buffered offline scans awaiting session reconciliation.
"""

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from app.core.config import settings
from app.repositories.base_repository import BaseRepository

logger = logging.getLogger(__name__)


class PendingScansRepository(BaseRepository):
    """Repository for pending offline scan data access"""

    collection_name = "pending_offline_scans"

    async def store_pending_scan(self, scan_data: dict[str, Any]) -> str:
        scan_data["buffered_at"] = datetime.now(UTC)
        scan_data["expires_at"] = datetime.now(UTC) + timedelta(
            hours=settings.PENDING_SCAN_TTL_HOURS
        )
        scan_data["reconciled"] = False

        return await self.create(scan_data)  # type: ignore[no-any-return]

    async def get_pending_scans_for_session(self, session_id: str) -> list[dict[str, Any]]:
        return await self.find_many(filters={"session_id": session_id, "reconciled": False})

    async def mark_reconciled(self, scan_id: str) -> None:
        await self.update(scan_id, {"reconciled": True, "reconciled_at": datetime.now(UTC)})

    async def mark_failed(self, scan_id: str, reason: str) -> None:
        await self.update(
            scan_id,
            {
                "reconciled": True,
                "reconciled_at": datetime.now(UTC),
                "reconcile_status": "FAILED",
                "failure_reason": reason,
            },
        )

    async def delete_pending_scan(self, scan_id: str) -> None:
        await self.delete(scan_id)

    async def get_expired_scans(self) -> list[dict[str, Any]]:
        cutoff = datetime.now(UTC)
        all_unreconciled = await self.find_many(filters={"reconciled": False})
        expired = []
        for scan in all_unreconciled:
            expires_at = scan.get("expires_at")
            if expires_at:
                if hasattr(expires_at, "timestamp"):
                    if expires_at.timestamp() < cutoff.timestamp():
                        expired.append(scan)
                elif isinstance(expires_at, datetime):
                    if expires_at < cutoff:
                        expired.append(scan)
        return expired
