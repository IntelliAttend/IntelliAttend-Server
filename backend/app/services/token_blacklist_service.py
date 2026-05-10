"""
Service for managing blacklisted JWT tokens.

Strategy:
  - Redis is the FAST PATH  (<1 ms lookups) for both JTI blacklists
    and user-level kill switches.
  - Firestore is the DURABLE FALLBACK for JTI records (survives Redis
    restarts, used for audit trail).
  - User-level revocation keys live ONLY in Redis because they are
    bounded by JWT_EXPIRES_IN TTL and auto-cleanup.
"""

import logging
from datetime import datetime
from typing import Optional

from google.cloud.firestore import FieldFilter

from fastapi import HTTPException, status

from app.core.config import settings
from app.core.firebase import db

logger = logging.getLogger(__name__)

# Redis key prefixes
_REDIS_JTI_PREFIX = "blacklist:jti:"
_REDIS_USER_REVOKE_PREFIX = "revoked_user:"


class TokenBlacklistService:
    COLLECTION_NAME = "token_blacklist"

    # ------------------------------------------------------------------
    # JTI-Level Blacklisting
    # ------------------------------------------------------------------

    @staticmethod
    async def blacklist_token(jti: str, expires_at: datetime):
        """
        Add a token's JTI to the blacklist in both Redis (fast) and
        Firestore (durable).

        Args:
            jti: Unique identifier baked into the JWT ('jti' claim).
            expires_at: When the token would have naturally expired.
                        Used as TTL for Redis and stored in Firestore
                        for the cleanup job.
        """
        from app.core.redis import redis_client  # lazy import to avoid circular deps

        # 1. Redis fast path — set with TTL so it self-cleans
        if redis_client:
            try:
                ttl_seconds = max(0, int((expires_at - datetime.utcnow()).total_seconds()))
                if ttl_seconds > 0:
                    await redis_client.set(
                        f"{_REDIS_JTI_PREFIX}{jti}",
                        "1",
                        ex=ttl_seconds,
                    )
                    logger.debug("JTI blacklisted in Redis: %s (TTL=%ds)", jti, ttl_seconds)
            except Exception as e:
                logger.error("Redis JTI blacklist write failed: %s", e)

        # 2. Firestore durable record
        try:
            await db.collection(TokenBlacklistService.COLLECTION_NAME).document(jti).set(
                {
                    "jti": jti,
                    "blacklisted_at": datetime.utcnow(),
                    "expires_at": expires_at,
                }
            )
            logger.info("Token JTI blacklisted in Firestore: %s", jti)
        except Exception as e:
            logger.error("Firestore JTI blacklist write failed: %s", e)

    @staticmethod
    async def is_token_blacklisted(jti: str) -> bool:
        """
        Check if a token's JTI is blacklisted.

        Checks Redis first; falls back to Firestore if Redis is down.
        Fail-closed: if both backends are unreachable, treats the token as
        blacklisted (conservative) so revoked tokens are never accepted.
        """
        if not jti:
            return False

        from app.core.redis import redis_client

        # 1. Redis fast path
        if redis_client:
            try:
                exists = await redis_client.exists(f"{_REDIS_JTI_PREFIX}{jti}")
                if exists:
                    return True
                # A Redis miss is authoritative ONLY if Redis is healthy.
                # We skip Firestore when Redis responds (even with "not found")
                # to avoid double-looking on every request.
                return False
            except Exception as e:
                logger.warning("Redis JTI check failed, falling back to Firestore: %s", e)

        # 2. Firestore fallback
        try:
            doc = await db.collection(TokenBlacklistService.COLLECTION_NAME).document(jti).get()
            return doc.exists
        except Exception as e:
            logger.error("Firestore JTI check also failed: %s", e)
            # Fail-closed: both backends unreachable → treat as blacklisted
            return True

    # ------------------------------------------------------------------
    # User-Level Global Revocation ("Kill Switch")
    # ------------------------------------------------------------------

    @staticmethod
    async def revoke_all_user_tokens(uid: str, ttl_seconds: Optional[int] = None):
        """
        Set a user-level kill switch in Redis.

        Any request that passes through get_current_user will see this key
        and immediately reject the token with 401, regardless of JTI.

        The key auto-expires after `ttl_seconds` (defaults to JWT_EXPIRES_IN),
        after which all tokens issued before the revocation have naturally
        expired anyway — no manual cleanup required.

        Args:
            uid: Firebase UID of the user.
            ttl_seconds: How long to hold the kill switch (seconds).
                         Defaults to JWT_EXPIRES_IN from settings.
        """
        from app.core.redis import redis_client

        if not redis_client:
            logger.error(
                "Redis unavailable — user-level revocation FAILED for %s. "
                "Admin must be notified: revocation infrastructure offline.",
                uid,
            )
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={
                    "error_code": "REVOCATION_FAILED",
                    "message": "Failed to revoke tokens. System infrastructure offline.",
                },
            )

        ttl = ttl_seconds if ttl_seconds is not None else settings.JWT_EXPIRES_IN
        try:
            await redis_client.set(
                f"{_REDIS_USER_REVOKE_PREFIX}{uid}",
                "1",
                ex=ttl,
            )
            logger.warning("🔒 User-level token revocation SET for uid=%s (TTL=%ds)", uid, ttl)
        except Exception as e:
            logger.error("Failed to set user revocation key for %s: %s", uid, e)

    @staticmethod
    async def is_user_revoked(uid: str) -> bool:
        """
        Check whether a global session kill switch is active for this user.
        """
        from app.core.redis import redis_client

        if not redis_client or not uid:
            return False

        try:
            return bool(await redis_client.exists(f"{_REDIS_USER_REVOKE_PREFIX}{uid}"))
        except Exception as e:
            logger.warning("Redis user revocation check failed for %s: %s", uid, e)
            return False

    @staticmethod
    async def clear_user_revocation(uid: str):
        """
        Remove the user-level kill switch from Redis.

        Called during a successful re-login after a permitted device swap,
        so the new device's token is not immediately rejected.

        Args:
            uid: Firebase UID of the user.
        """
        from app.core.redis import redis_client

        if not redis_client or not uid:
            return

        try:
            await redis_client.delete(f"{_REDIS_USER_REVOKE_PREFIX}{uid}")
            logger.info("✅ User revocation key cleared for uid=%s", uid)
        except Exception as e:
            logger.error("Failed to clear user revocation key for %s: %s", uid, e)

    # ------------------------------------------------------------------
    # Maintenance
    # ------------------------------------------------------------------

    @staticmethod
    async def cleanup_expired_tokens():
        """
        Delete JTI documents from Firestore that have already expired
        naturally. Run this as a scheduled background task.

        Note: Redis entries self-clean via TTL — only Firestore needs this.
        """
        try:
            now = datetime.utcnow()
            expired_query = db.collection(TokenBlacklistService.COLLECTION_NAME).where(
                filter=FieldFilter("expires_at", "<", now)
            )
            async for doc in expired_query.stream():
                await doc.reference.delete()
            logger.info("✅ Cleaned up expired JTI records from Firestore blacklist")
        except Exception as e:
            logger.error("Error cleaning up expired blacklisted tokens: %s", e)
