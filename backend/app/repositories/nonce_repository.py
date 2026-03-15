"""
Nonce Repository - Tracks used nonces to prevent replay attacks
"""

import logging
from datetime import datetime, timedelta
from typing import Any

from app.core.firebase import db, SERVER_TIMESTAMP
from app.repositories.base_repository import BaseRepository

logger = logging.getLogger(__name__)

class NonceRepository(BaseRepository):
    """Repository for managing nonces and preventing replays"""
    
    collection_name = "used_nonces"

    async def is_nonce_used(self, nonce: str, scope: str) -> bool:
        """
        Check if a nonce has been used within a specific scope (e.g., 'play_integrity')
        
        Args:
            nonce: The unique nonce string
            scope: Context of the nonce (to allow same nonce in different systems if needed)
            
        Returns:
            True if nonce was already used, False otherwise
        """
        doc_id = f"{scope}_{nonce}"
        doc = await self.get_by_id(doc_id)
        return doc is not None

    async def mark_nonce_used(self, nonce: str, scope: str, expires_in_hours: int = 24):
        """
        Mark a nonce as used with an expiration time for cleanup
        
        Args:
            nonce: The unique nonce string
            scope: Context of the nonce
            expires_in_hours: How long to keep the nonce record
        """
        doc_id = f"{scope}_{nonce}"
        expiry = datetime.utcnow() + timedelta(hours=expires_in_hours)
        
        await self.create({
            "nonce": nonce,
            "scope": scope,
            "used_at": SERVER_TIMESTAMP,
            "expires_at": expiry
        }, doc_id=doc_id)
        
        logger.debug(f"Nonce marked as used: {doc_id}")

    async def cleanup_expired_nonces(self):
        """Delete nonces that have passed their expiration time"""
        now = datetime.utcnow()
        expired_query = self.db.collection(self.collection_name) \
            .where("expires_at", "<", now)
            
        # We process in batches for efficiency
        docs = expired_query.limit(100).stream()
        deleted = 0
        async for doc in docs:
            await doc.reference.delete()
            deleted += 1
            
        if deleted > 0:
            logger.info(f"Cleaned up {deleted} expired nonces")
        return deleted
