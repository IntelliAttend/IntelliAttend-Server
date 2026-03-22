"""
Resolution Repository - Persistence layer for Store & Forward Engine
Handles queueing of offline sync payloads and resolution state.
"""

import logging
from typing import Any
from datetime import datetime

from app.repositories.base_repository import BaseRepository
from app.core.firebase import SERVER_TIMESTAMP

logger = logging.getLogger(__name__)


class SyncQueueRepository(BaseRepository):
    """In-memory queue simulated via Firestore for persistence and atomicity"""
    collection_name = "sync_ingestion_queue"

    async def enqueue(self, payload_type: str, data: dict[str, Any], local_id: str) -> str:
        """Add payload to queue with idempotency check (local_id as doc ID)"""
        # doc_id is local_id to ensure idempotency at the database level
        doc_data = {
            **data,
            "payload_type": payload_type,
            "ingested_at": SERVER_TIMESTAMP,
            "processing_status": "queued"
        }
        return await self.create(doc_data, doc_id=local_id)


class OfflineSessionRepository(BaseRepository):
    """Stores verified offline faculty sessions (Seeds)"""
    collection_name = "offline_sessions_registry"

    async def get_by_seed(self, crypto_seed: str) -> dict[str, Any] | None:
        """Find faculty session by its unique cryptographic seed"""
        return await self.find_one({"crypto_seed": crypto_seed})


class OfflineScanRepository(BaseRepository):
    """Stores student scans that are pending or resolved"""
    collection_name = "offline_scans_registry"

    async def get_pending_scans_by_seed(self, crypto_seed: str) -> list[dict[str, Any]]:
        """Find student scans waiting for a specific faculty seed"""
        return await self.find_many(filters={"crypto_seed": crypto_seed, "status": "pending"})


class ResolutionAuditRepository(BaseRepository):
    """Immutable audit log for every resolution step"""
    collection_name = "resolution_audit_log"

    async def log_event(self, event_type: str, details: dict[str, Any]) -> None:
        """Record an audit event"""
        await self.create({
            "event_type": event_type,
            "details": details,
            "timestamp": SERVER_TIMESTAMP
        })
