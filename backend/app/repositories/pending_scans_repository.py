"""
Pending Scans Repository - Handles buffered offline scans awaiting session reconciliation.

Part of the Orphaned Scans Fix: when student scans arrive before the faculty's
session seed, they are stored here and reconciled once the session appears.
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
        """
        Buffer an offline scan that arrived before its session exists.

        Args:
            scan_data: Full submission payload + metadata

        Returns:
            Created document ID
        """
        from app.core.firebase import SERVER_TIMESTAMP

        scan_data["buffered_at"] = SERVER_TIMESTAMP
        scan_data["expires_at"] = datetime.now(UTC) + timedelta(
            hours=settings.PENDING_SCAN_TTL_HOURS
        )
        scan_data["reconciled"] = False

        return await self.create(scan_data)

    async def get_pending_scans_for_session(
        self, session_id: str
    ) -> list[dict[str, Any]]:
        """
        Get all unreconciled pending scans for a specific session.

        Args:
            session_id: The session ID to match against

        Returns:
            List of pending scan documents
        """
        return await self.find_many(
            filters={"session_id": session_id, "reconciled": False}
        )

    async def mark_reconciled(self, scan_id: str) -> None:
        """
        Mark a pending scan as successfully reconciled.

        Args:
            scan_id: Document ID of the pending scan
        """
        from app.core.firebase import SERVER_TIMESTAMP

        await self.update(
            scan_id, {"reconciled": True, "reconciled_at": SERVER_TIMESTAMP}
        )

    async def mark_failed(self, scan_id: str, reason: str) -> None:
        """
        Permanently close a pending scan that cannot be reconciled.

        Used when the target session has been deleted (not merely ended), or when
        the scan is definitively invalid (e.g. QR expired beyond recovery window).
        Setting reconciled=True prevents infinite retry loops in reconcile_session().

        Args:
            scan_id: Document ID of the pending scan
            reason:  Short reason code, e.g. "SESSION_DELETED", "QR_EXPIRED"
        """
        from app.core.firebase import SERVER_TIMESTAMP

        await self.update(
            scan_id,
            {
                "reconciled": True,
                "reconciled_at": SERVER_TIMESTAMP,
                "reconcile_status": "FAILED",
                "failure_reason": reason,
            },
        )

    async def delete_pending_scan(self, scan_id: str) -> None:
        """
        Delete a pending scan document.

        Args:
            scan_id: Document ID to delete
        """
        await self.delete(scan_id)

    async def get_expired_scans(self) -> list[dict[str, Any]]:
        """
        Get all pending scans that have exceeded the TTL window.

        Returns:
            List of expired scan documents
        """
        cutoff = datetime.now(UTC)
        # Firestore doesn't support < on non-indexed fields easily,
        # so we query all unreconciled and filter in-memory
        all_unreconciled = await self.find_many(filters={"reconciled": False})
        expired = []
        for scan in all_unreconciled:
            expires_at = scan.get("expires_at")
            if expires_at:
                # Handle both datetime objects and Firestore timestamps
                if hasattr(expires_at, "timestamp"):
                    if expires_at.timestamp() < cutoff.timestamp():
                        expired.append(scan)
                elif isinstance(expires_at, datetime):
                    if expires_at < cutoff:
                        expired.append(scan)
        return expired
