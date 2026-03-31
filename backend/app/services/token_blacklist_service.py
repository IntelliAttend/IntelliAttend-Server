"""
Service for managing blacklisted JWT tokens using Firestore
"""

import logging
from datetime import datetime
from google.cloud.firestore import FieldFilter
from app.core.firebase import db

logger = logging.getLogger(__name__)

class TokenBlacklistService:
    COLLECTION_NAME = "token_blacklist"

    @staticmethod
    async def blacklist_token(jti: str, expires_at: datetime):
        """
        Add a token's JTI to the blacklist.
        
        Args:
            jti: Unique ID of the token
            expires_at: When the token would have naturally expired
        """
        try:
            await db.collection(TokenBlacklistService.COLLECTION_NAME).document(jti).set({
                "jti": jti,
                "blacklisted_at": datetime.utcnow(),
                "expires_at": expires_at
            })
            logger.info(f"Token blacklisted: {jti}")
        except Exception as e:
            logger.error(f"Error blacklisting token: {e}")

    @staticmethod
    async def is_token_blacklisted(jti: str) -> bool:
        """
        Check if a token's JTI is in the blacklist.
        """
        if not jti:
            return False
        
        try:
            doc = await db.collection(TokenBlacklistService.COLLECTION_NAME).document(jti).get()
            return doc.exists
        except Exception as e:
            logger.error(f"Error checking token blacklist: {e}")
            return False

    @staticmethod
    async def cleanup_expired_tokens():
        """
        Delete tokens from the blacklist that have already expired naturally.
        """
        try:
            now = datetime.utcnow()
            expired_query = db.collection(TokenBlacklistService.COLLECTION_NAME).where(filter=FieldFilter("expires_at", "<", now))
            
            async for doc in expired_query.stream():
                await doc.reference.delete()
                
            logger.info("Cleaned up expired blacklisted tokens")
        except Exception as e:
            logger.error(f"Error cleaning up expired blacklisted tokens: {e}")
