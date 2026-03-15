"""
ActiveSessions Service - Manages Firestore real-time token synchronization
Handles token rotation, storage, and cleanup for active attendance sessions
"""

import logging
from datetime import UTC, datetime

from app.utils.token_generator import TokenGenerator

logger = logging.getLogger(__name__)


from app.repositories.session_repository import ActiveSessionRepository

logger = logging.getLogger(__name__)


class ActiveSessionsService:
    """
    Manages the ActiveSessions Firestore collection for real-time QR token distribution
    """

    COLLECTION_NAME = "ActiveSessions"

    def __init__(self, active_session_repo: ActiveSessionRepository = None):
        self.active_session_repo = active_session_repo or ActiveSessionRepository()

    @staticmethod
    async def create_active_session(
        session_id: str,
        class_id: str = "UNKNOWN",
        room_id: str = "UNKNOWN",
        subject_id: str = "UNKNOWN",
    ) -> dict:
        """
        Initialize ActiveSessions document for a new session
        """
        from app.core.firebase import SERVER_TIMESTAMP, db

        # STABILIZATION: Expire any existing active sessions
        try:
            old_sessions = (
                db.collection(ActiveSessionsService.COLLECTION_NAME)
                .where("status", "==", "active")
                .stream()
            )

            async for doc in old_sessions:
                if doc.id != session_id:
                    await doc.reference.update(
                        {"status": "expired", "endedAt": SERVER_TIMESTAMP}
                    )
                    logger.info("Cleaned up orphaned session: %s", doc.id)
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

        # Create ActiveSessions document
        doc_data = {
            "sessionId": session_id,
            "currentToken": token_data["token"],
            "previousToken": None,
            "currentTimestamp": token_data["timestamp"],
            "previousTimestamp": None,
            "currentExpiry": token_data["expiry"],
            "previousExpiry": None,
            "serverTime": SERVER_TIMESTAMP,
            "sequence": 1,
            "status": "active",
            "classId": class_id,
            "roomId": room_id,
            "subjectId": subject_id,
            "createdAt": SERVER_TIMESTAMP,
            "lastRotation": SERVER_TIMESTAMP,
        }

        active_session_ref = db.collection(ActiveSessionsService.COLLECTION_NAME).document(
            session_id
        )
        await active_session_ref.set(doc_data)

        logger.info("ActiveSession created: %s (Seq: 1)", session_id)

        return token_data

    @staticmethod
    async def rotate_token(session_id: str) -> dict | None:
        """
        Rotate token for a session
        """
        from app.core.firebase import SERVER_TIMESTAMP, db

        active_session_ref = db.collection(ActiveSessionsService.COLLECTION_NAME).document(
            session_id
        )
        active_session_doc = await active_session_ref.get()

        if not active_session_doc.exists:
            logger.warning("ActiveSession not found: %s", session_id)
            return None

        active_data = active_session_doc.to_dict()

        if active_data.get("status") != "active":
            logger.warning("ActiveSession not active: %s", session_id)
            return None

        # Generate new token
        next_sequence = active_data.get("sequence", 0) + 1
        new_token_data = TokenGenerator.generate_token(
            session_id=session_id,
            class_id=active_data.get("classId", "UNKNOWN"),
            room_id=active_data.get("roomId", "UNKNOWN"),
            subject_id=active_data.get("subjectId", "UNKNOWN"),
            sequence=next_sequence,
        )

        # Update document
        update_data = {
            "previousToken": active_data.get("currentToken"),
            "previousTimestamp": active_data.get("currentTimestamp"),
            "previousExpiry": active_data.get("currentExpiry"),
            "currentToken": new_token_data["token"],
            "currentTimestamp": new_token_data["timestamp"],
            "currentExpiry": new_token_data["expiry"],
            "sequence": next_sequence,
            "serverTime": SERVER_TIMESTAMP,
            "lastRotation": SERVER_TIMESTAMP,
        }

        await active_session_ref.update(update_data)

        logger.info("Token rotated for %s - Seq: %d", session_id, next_sequence)

        return new_token_data

    @staticmethod
    async def get_active_session(session_id: str) -> dict | None:
        """
        Get current ActiveSession data
        """
        from app.core.firebase import db
        active_session_ref = db.collection(ActiveSessionsService.COLLECTION_NAME).document(
            session_id
        )
        active_session_doc = await active_session_ref.get()

        if not active_session_doc.exists:
            return None

        return active_session_doc.to_dict()

    @staticmethod
    async def end_active_session(session_id: str) -> bool:
        """
        Mark ActiveSession as expired
        """
        from app.core.firebase import SERVER_TIMESTAMP, db
        active_session_ref = db.collection(ActiveSessionsService.COLLECTION_NAME).document(
            session_id
        )

        doc = await active_session_ref.get()
        if not doc.exists:
            return False

        await active_session_ref.update(
            {"status": "expired", "endedAt": SERVER_TIMESTAMP}
        )

        logger.info("ActiveSession ended: %s", session_id)

        return True

    @staticmethod
    async def get_all_active_sessions() -> list:
        """
        Get all active session IDs
        """
        from app.core.firebase import SERVER_TIMESTAMP, db
        active_sessions = (
            db.collection(ActiveSessionsService.COLLECTION_NAME)
            .where("status", "==", "active")
            .stream()
        )

        active_ids = []
        now = datetime.now(UTC).timestamp()

        async for doc in active_sessions:
            data = doc.to_dict()
            created_at = data.get("createdAt")

            if created_at:
                if hasattr(created_at, "timestamp"):
                    created_ts = created_at.timestamp()
                else:
                    created_ts = float(created_at)

                if (now - created_ts) > 7200:  # 2 hours
                    await doc.reference.update(
                        {"status": "expired", "endedAt": SERVER_TIMESTAMP}
                    )
                    logger.info("Expired stale orphaned session: %s", doc.id)
                    continue

            active_ids.append(doc.id)

        return active_ids

    @staticmethod
    async def validate_token_against_session(
        token: str, session_id: str
    ) -> tuple[bool, str | None]:
        """
        Validate a scanned token against a specific session's active tokens
        """
        # First validate token structure and timestamp
        is_valid, payload, error_msg = TokenGenerator.validate_token(token)

        if not is_valid:
            return False, error_msg

        # Check session ID matches
        token_session_id = payload.get("sid")
        if token_session_id != session_id:
            return False, f"Token session mismatch: expected {session_id}, got {token_session_id}"

        # Get ActiveSession data
        active_session_data = await ActiveSessionsService.get_active_session(session_id)

        if not active_session_data:
            return False, "ActiveSession not found"

        if active_session_data.get("status") != "active":
            return False, "Session is not active"

        # Check if token matches current OR previous token
        current_token = active_session_data.get("currentToken")
        previous_token = active_session_data.get("previousToken")

        if token == current_token or token == previous_token:
            return True, None

        return False, "Token does not match current or previous session tokens"

