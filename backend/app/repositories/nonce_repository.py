"""
Nonce Repository - Tracks used nonces to prevent replay attacks
"""

import logging
from datetime import datetime, timedelta, timezone

from app.repositories.base_repository import BaseRepository

logger = logging.getLogger(__name__)


class NonceRepository(BaseRepository):
    """Repository for managing nonces and preventing replays"""

    collection_name = "used_nonces"

    async def is_nonce_used(self, nonce: str, scope: str) -> bool:
        doc_id = f"{scope}_{nonce}"
        doc = await self.get_by_id(doc_id)
        return doc is not None

    async def mark_nonce_used(self, nonce: str, scope: str, expires_in_hours: int = 24):
        doc_id = f"{scope}_{nonce}"
        expiry = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(hours=expires_in_hours)

        await self.create(
            {
                "nonce": nonce,
                "scope": scope,
                "used_at": datetime.now(timezone.utc),
                "expires_at": expiry,
            },
            doc_id=doc_id,
        )

        logger.debug(f"Nonce marked as used: {doc_id}")

    async def cleanup_expired_nonces(self):
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        all_nonces = await self.find_many(filters={})
        deleted = 0
        for doc in all_nonces:
            expires_at = doc.get("expires_at")
            if expires_at:
                if hasattr(expires_at, "timestamp"):
                    if expires_at.timestamp() < now.timestamp():
                        await self.delete(doc["id"])
                        deleted += 1
                elif isinstance(expires_at, datetime):
                    if expires_at < now:
                        await self.delete(doc["id"])
                        deleted += 1

        if deleted > 0:
            logger.info(f"Cleaned up {deleted} expired nonces")
        return deleted
