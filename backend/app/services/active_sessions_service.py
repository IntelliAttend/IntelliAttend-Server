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

from app.core.redis import redis_client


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
    ) -> dict:
        """
        Initialize ActiveSessions document for a new session in both Firestore and Redis.
        """
        from app.core.firebase import SERVER_TIMESTAMP, db

        # STABILIZATION: Expire any existing active sessions in Firestore
        try:
            old_sessions = (
                db.collection(ActiveSessionsService.COLLECTION_NAME)
                .where(filter=FieldFilter("status", "==", "active"))
                .stream()
            )
            async for doc in old_sessions:
                if doc.id != session_id:
                    await doc.reference.update({"status": "expired", "endedAt": SERVER_TIMESTAMP})
                    # Also invalidate in Redis if exists
                    if redis_client:
                        await redis_client.delete(f"{ActiveSessionsService.REDIS_PREFIX}{doc.id}")
        except Exception as e:
            logger.warning("Warning during session cleanup: %s", e)

        # Generate initial token
        token_data = TokenGenerator.generate_token(
            session_id=session_id,
            class_id=class_id,
            room_id=room_id,
            subject_id=subject_id,
            sequence=1,
        )

        doc_data = {
            "session_id": session_id,
            "current_token": token_data["token"],
            "previous_token": None,
            "current_token_generated_at": token_data["timestamp"],
            "previous_token_generated_at": None,
            "current_token_expires_at": token_data["expiry"],
            "previous_token_expires_at": None,
            "rotation_sequence": 1,
            "status": "active",
            "class_id": class_id,
            "room_id": room_id,
            "subject_id": subject_id,
            "created_at": datetime.now(UTC).isoformat(),
        }

        # 1. Write to Redis (Fast Path)
        if redis_client:
            try:
                await redis_client.set(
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
    async def rotate_token(session_id: str) -> dict | None:
        """
        Rotate token for a session - Updates both Redis and Firestore.
        """
        from app.core.firebase import SERVER_TIMESTAMP, db

        # 1. Try to get from Redis first (Fast Path)
        active_data = None
        if redis_client:
            cached = await redis_client.get(f"{ActiveSessionsService.REDIS_PREFIX}{session_id}")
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

        # 3. Update Redis
        if redis_client:
            await redis_client.set(
                f"{ActiveSessionsService.REDIS_PREFIX}{session_id}",
                json.dumps(active_data),
                ex=7200,
            )

        # 4. Update Firestore
        firestore_update = active_data.copy()
        firestore_update["server_time"] = SERVER_TIMESTAMP
        firestore_update["last_rotation_at"] = SERVER_TIMESTAMP
        await db.collection(ActiveSessionsService.COLLECTION_NAME).document(session_id).update(
            firestore_update
        )

        return new_token_data

    @staticmethod
    async def get_active_session(session_id: str) -> dict | None:
        if redis_client:
            cached = await redis_client.get(f"{ActiveSessionsService.REDIS_PREFIX}{session_id}")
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
        if redis_client:
            try:
                await redis_client.delete(f"{ActiveSessionsService.REDIS_PREFIX}{session_id}")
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
    ) -> tuple[bool, str | None]:
        # First validate token structure (local CPU only)
        is_valid, payload, error_msg = TokenGenerator.validate_token(token)
        if not is_valid:
            return False, error_msg

        # Session ID check
        if payload.get("sid") != session_id:
            return False, "Token session mismatch"

        # Get ActiveSession data (Redis Fast Path)
        active_session_data = await ActiveSessionsService.get_active_session(session_id)
        if not active_session_data or active_session_data.get("status") != "active":
            return False, "Session is not active"

        # Verify token match
        if token in [
            active_session_data.get("current_token"),
            active_session_data.get("previous_token"),
        ]:
            return True, None

        return False, "Token does not match"
