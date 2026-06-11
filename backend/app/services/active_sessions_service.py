"""
ActiveSessions Service - Manages Firestore real-time token synchronization
Handles token rotation, storage, and cleanup for active attendance sessions
"""

import logging
from datetime import UTC, datetime

from google.cloud.firestore import FieldFilter

from app.utils.token_generator import TokenGenerator

logger = logging.getLogger(__name__)


import json

from app.core import redis as redis_core


class ActiveSessionsService:
    """
    Manages the ActiveSessions collection for real-time QR token distribution.
    Optimized with Redis for <5ms token validation.
    """

    COLLECTION_NAME = "ActiveSessions"
    REDIS_PREFIX = "active_session:"

    @staticmethod
    async def create_active_session(
        session_id: str,
        class_id: str = "UNKNOWN",
        room_id: str = "UNKNOWN",
        subject_id: str = "UNKNOWN",
        subject_name: str = "UNKNOWN",
        faculty_id: str = "UNKNOWN",
        faculty_name: str = "UNKNOWN",
        expected_count: int = 0,
        session_secret: str | None = None,
    ) -> dict:
        """
        Initialize ActiveSessions document for a new session in both Firestore and Redis.
        SSOT: This document is the SINGLE SOURCE OF TRUTH for live metadata.
        """
        from app.core.firebase import SERVER_TIMESTAMP, db

        # ... cleanup logic omitted for brevity in instruction ...
        
        # Generate initial token
        token_data = TokenGenerator.generate_token(
            session_id=session_id,
            session_secret=session_secret,
            class_id=class_id,
            room_id=room_id,
            subject_id=subject_id,
            sequence=1,
        )

        doc_data = {
            "session_id": session_id,
            "session_secret": session_secret,
            "current_token": token_data["token"],
            "previous_token": None,
            "current_token_generated_at": token_data["timestamp"],
            "previous_token_generated_at": None,
            "current_token_expires_at": token_data["expiry"],
            "previous_token_expires_at": None,
            "rotation_sequence": 1,
            "status": "active",
            "section_id": class_id, # UNIFIED: section_id and class_id are synonymous in SSOT
            "class_id": class_id,
            "room_id": room_id,
            "subject_id": subject_id,
            "subject_name": subject_name,
            "faculty_id": faculty_id,
            "faculty_name": faculty_name,
            "present_count": 0,
            "expected_count": expected_count,
            "created_at": datetime.now(UTC).isoformat(),
        }

        # 1. Write to Redis (Fast Path)
        if redis_core.redis_client:
            try:
                await redis_core.redis_client.set(
                    f"{ActiveSessionsService.REDIS_PREFIX}{session_id}",
                    json.dumps(doc_data),
                    ex=7200,  # 2 hour expiry for Redis cache
                )
                logger.info("✅ ActiveSession cached in Redis: %s", session_id)
            except Exception as e:
                logger.error("Failed to cache ActiveSession in Redis: %s", e)

        # 2. Write to Firestore (Persistence)
        active_session_ref = db.collection(ActiveSessionsService.COLLECTION_NAME).document(
            session_id
        )
        # Add server timestamp for Firestore
        firestore_data = doc_data.copy()
        firestore_data["server_time"] = SERVER_TIMESTAMP
        firestore_data["last_rotation_at"] = SERVER_TIMESTAMP
        await active_session_ref.set(firestore_data)

        return token_data

    @staticmethod
    async def get_all_active_sessions() -> list[str]:
        """
        Fetch all session IDs currently marked as active in Firestore.
        """
        from app.core.firebase import db

        active_sessions = (
            db.collection(ActiveSessionsService.COLLECTION_NAME)
            .where(filter=FieldFilter("status", "==", "active"))
            .stream()
        )
        return [doc.id async for doc in active_sessions]

    @staticmethod
    async def rotate_token(session_id: str, sync_to_firestore: bool = True) -> dict | None:
        """
        Rotate token for a session.
        
        Cost Optimization (v6.0):
        - When sync_to_firestore=False: Only updates Redis (0 Firestore ops, <1ms)
        - When sync_to_firestore=True: Updates both Redis AND Firestore (2 ops)
        
        The scheduler calls this every 5s but only syncs to Firestore every 6th
        rotation (30s), reducing writes by ~83%.
        """
        from app.core.firebase import SERVER_TIMESTAMP, db

        # 1. Try to get from Redis first (Fast Path)
        active_data = None
        if redis_core.redis_client:
            cached = await redis_core.redis_client.get(f"{ActiveSessionsService.REDIS_PREFIX}{session_id}")
            if cached:
                active_data = json.loads(cached)

        # 2. Fallback to Firestore
        if not active_data:
            active_session_ref = db.collection(ActiveSessionsService.COLLECTION_NAME).document(
                session_id
            )
            doc = await active_session_ref.get()
            if not doc.exists:
                return None
            active_data = doc.to_dict()

        if active_data.get("status") != "active":
            return None

        # Generate new token
        next_sequence = active_data.get("rotation_sequence", 0) + 1
        new_token_data = TokenGenerator.generate_token(
            session_id=session_id,
            session_secret=active_data.get("session_secret"),
            class_id=active_data.get("class_id", "UNKNOWN"),
            room_id=active_data.get("room_id", "UNKNOWN"),
            subject_id=active_data.get("subject_id", "UNKNOWN"),
            sequence=next_sequence,
        )

        # Updated data
        active_data.update(
            {
                "previous_token": active_data.get("current_token"),
                "previous_token_generated_at": active_data.get("current_token_generated_at"),
                "previous_token_expires_at": active_data.get("current_token_expires_at"),
                "current_token": new_token_data["token"],
                "current_token_generated_at": new_token_data["timestamp"],
                "current_token_expires_at": new_token_data["expiry"],
                "rotation_sequence": next_sequence,
            }
        )

        # 3. Always update Redis (fast path for QR validation)
        if redis_core.redis_client:
            redis_key = f"{ActiveSessionsService.REDIS_PREFIX}{session_id}"
            # Serialization fix: Convert DatetimeWithNanoseconds to ISO strings
            serializable_data = {}
            for k, v in active_data.items():
                if hasattr(v, "isoformat"):
                    serializable_data[k] = v.isoformat()
                else:
                    serializable_data[k] = v

            await redis_core.redis_client.set(
                redis_key,
                json.dumps(serializable_data),
                ex=7200,
            )
            logger.info("🚀 Redis Update: %s (Seq: %d)", redis_key, next_sequence)

        # 4. Conditionally update Firestore (cost optimization)
        if sync_to_firestore:
            firestore_update = active_data.copy()
            firestore_update["server_time"] = SERVER_TIMESTAMP
            firestore_update["last_rotation_at"] = SERVER_TIMESTAMP
            await db.collection(ActiveSessionsService.COLLECTION_NAME).document(session_id).update(
                firestore_update
            )

        return new_token_data

    @staticmethod
    async def get_active_session(session_id: str) -> dict | None:
        if redis_core.redis_client:
            cached = await redis_core.redis_client.get(f"{ActiveSessionsService.REDIS_PREFIX}{session_id}")
            if cached:
                return json.loads(cached)

        from app.core.firebase import db

        doc = await db.collection(ActiveSessionsService.COLLECTION_NAME).document(session_id).get()
        return doc.to_dict() if doc.exists else None

    @staticmethod
    async def end_active_session(session_id: str) -> bool:
        """
        End a session and perform clean up across Redis and all Firestore collections.
        """
        # 1. Clear Redis (The Fast Path)
        if redis_core.redis_client:
            try:
                await redis_core.redis_client.delete(f"{ActiveSessionsService.REDIS_PREFIX}{session_id}")
                logger.info("🗑️ Redis: Session %s evicted from cache", session_id)
            except Exception as e:
                logger.error("Redis eviction failed: %s", e)

        # 2. Update Firestore (The Source of Truth)
        from app.core.firebase import SERVER_TIMESTAMP, db

        batch = db.batch()

        # A. Update ActiveSessions (Legacy/QR distribution)
        as_ref = db.collection(ActiveSessionsService.COLLECTION_NAME).document(session_id)
        batch.update(as_ref, {"status": "expired", "endedAt": SERVER_TIMESTAMP})

        # B. Update ActiveSessions (New Reactive Bus)
        reactive_ref = db.collection("ActiveSessions").document(session_id)
        batch.update(reactive_ref, {"status": "ended", "ended_at": SERVER_TIMESTAMP})

        # C. Update sessions (Audit/Permanent record)
        audit_ref = db.collection("sessions").document(session_id)
        batch.update(audit_ref, {"status": "ended", "ended_at": SERVER_TIMESTAMP})

        try:
            await batch.commit()
            logger.info(
                "📀 Firestore: Session %s marked as ended across all collections", session_id
            )
            return True
        except Exception as e:
            logger.error("Failed to commit session end batch for %s: %s", session_id, e)
            return False

    @staticmethod
    async def validate_token_against_session(
        token: str, session_id: str
    ) -> tuple[bool, str | None, dict | None]:
        # Get ActiveSession data (Redis Fast Path)
        # We fetch this early to get the session_secret for legacy fallback
        active_session_data = await ActiveSessionsService.get_active_session(session_id)
        if not active_session_data or active_session_data.get("status") != "active":
            return False, "Session is not active", None

        # 1. Try Modern Protocol (Rich IATT Tokens)
        if token.startswith(TokenGenerator.QR_TOKEN_PREFIX):
            # First validate token structure and signature using session_secret
            session_secret = active_session_data.get("session_secret")
            
            is_valid, payload, error_msg = TokenGenerator.validate_token(token, session_secret)
            if not is_valid:
                return False, error_msg, active_session_data

            # Session ID check
            if payload.get("session_id") != session_id:
                return False, "Token session mismatch", active_session_data

            # GOLDEN CONTRACT: If the math passes with session_secret and timestamp is valid,
            # we accept it. The string match is just an optimization.
            return True, None, active_session_data

        # 2. Fallback to Legacy Protocol (v3.0 Simple TOTP)
        # If token is a 64-char hex string, treat as raw TOTP digest
        if len(token) == 64 and all(c in "0123456789abcdefABCDEF" for c in token):
            from app.utils.totp_validator import TOTPValidator
            
            session_secret = active_session_data.get("session_secret")
            if not session_secret:
                return False, "Session secret missing for legacy validation", active_session_data
                
            is_valid = TOTPValidator.validate_token(session_secret, token)
            if is_valid:
                return True, None, active_session_data
            
            return False, "Legacy TOTP validation failed", active_session_data

        return False, "Invalid token protocol", active_session_data
    @staticmethod
    async def increment_attendance_and_check_completion(session_id: str) -> bool:
        """
        Atomically increment present_count and end session if full.
        Returns True if the session was ended (full class).
        """
        from google.cloud.firestore import Increment
        from app.core.firebase import db

        as_ref = db.collection(ActiveSessionsService.COLLECTION_NAME).document(session_id)

        try:
            # 1. Update present_count
            await as_ref.update({"present_count": Increment(1)})

            # 2. Re-read to check if we hit the limit
            # NOTE: There is a tiny race condition here between reading and marking as ended,
            # but it's acceptable for this use case as the session will eventually end.
            updated_doc = await as_ref.get()
            if not updated_doc.exists:
                return False

            data = updated_doc.to_dict()
            present_count = data.get("present_count", 0)
            expected_count = data.get("expected_count", 0)

            if expected_count > 0 and present_count >= expected_count:
                logger.info("🎯 Session %s is FULL (%d/%d). Ending session.", session_id, present_count, expected_count)
                await ActiveSessionsService.end_active_session(session_id)
                return True

            # 3. Update Redis cache with the new count (Optional but helpful for sync)
            if redis_core.redis_client:
                cached = await redis_core.redis_client.get(f"{ActiveSessionsService.REDIS_PREFIX}{session_id}")
                if cached:
                    cached_data = json.loads(cached)
                    cached_data["present_count"] = present_count
                    await redis_core.redis_client.set(
                        f"{ActiveSessionsService.REDIS_PREFIX}{session_id}",
                        json.dumps(cached_data),
                        ex=7200
                    )

            return False
        except Exception as e:
            logger.error("Error incrementing attendance for session %s: %s", session_id, e)
            return False
