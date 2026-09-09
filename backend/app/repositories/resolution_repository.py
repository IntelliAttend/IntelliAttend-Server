"""
Resolution Repository - Persistence layer for Store & Forward Engine
Handles queueing of offline sync payloads and resolution state.
"""

import logging
from datetime import UTC, datetime, timezone
from typing import Any

from app.repositories.base_repository import BaseRepository

logger = logging.getLogger(__name__)


class SyncQueueRepository(BaseRepository):
    """In-memory queue for persistence and atomicity"""

    collection_name = "sync_ingestion_queue"

    async def enqueue(self, payload_type: str, data: dict[str, Any], local_id: str) -> str:
        doc_data = {
            **data,
            "payload_type": payload_type,
            "ingested_at": datetime.now(UTC),
            "processing_status": "queued",
        }
        return await self.create(doc_data, doc_id=local_id)  # type: ignore[no-any-return]


class OfflineSessionRepository(BaseRepository):
    """Stores verified offline faculty sessions (Seeds)"""

    collection_name = "offline_sessions_registry"

    async def get_by_seed(self, crypto_seed: str) -> dict[str, Any] | None:
        return await self.find_one({"crypto_seed": crypto_seed})


class OfflineScanRepository(BaseRepository):
    """Stores student scans that are pending or resolved"""

    collection_name = "offline_scans_registry"

    async def get_pending_scans_by_seed(self, crypto_seed: str) -> list[dict[str, Any]]:
        return await self.find_many(filters={"crypto_seed": crypto_seed, "status": "pending"})


class ResolutionAuditRepository(BaseRepository):
    """Immutable audit log for every resolution step"""

    collection_name = "resolution_audit_log"

    async def log_event(self, event_type: str, details: dict[str, Any]) -> None:
        await self.create(
            {"event_type": event_type, "details": details, "timestamp": datetime.now(UTC)}
        )
