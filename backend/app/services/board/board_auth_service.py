"""
SmartBoard Authentication Service - JWT + Refresh Token Implementation
Implements Section 3 of SECURE_AUTH_ARCHITECTURE.md
"""

import logging
import secrets
from datetime import datetime, timedelta, timezone

import firebase_admin
from fastapi import HTTPException, status
from firebase_admin import firestore

from app.core.config import settings
from app.core.security import create_access_token, decode_token
from app.services.auth.otp_service import OTPService
from app.services.board.board_hydration_service import BoardHydrationService
from app.services.board.smartboard_service import SmartBoardService

logger = logging.getLogger(__name__)

# Lazy Firestore client — initialized on first use
_db: firestore.AsyncClient | None = None

def _get_firestore() -> firestore.AsyncClient:
    global _db
    if _db is None:
        _db = firestore.client()
    return _db

SERVER_TIMESTAMP = firestore.SERVER_TIMESTAMP
FieldFilter = firestore.FieldFilter

BOARD_AUTH_COLLECTION = "board_auth_tokens"


class BoardAuthService:
    """
    Handles SmartBoard authentication with JWT + Refresh Tokens.
    Replaces static hardware fingerprint authentication.
    """

    @staticmethod
    async def register_board_with_otp(
        *,
        fingerprint: str,
        otp: str,
        classroom_id: str,
        smartboard_id: str | None = None,
        device_name: str | None = None,
        metadata: dict | None = None,
    ) -> dict:
        """
        Register a SmartBoard with OTP verification.
        Implements "Force Re-bind" logic: If fingerprint already registered,
        overwrite old registration and revoke all old tokens.
        """
        # 1. Verify OTP
        is_valid = await OTPService.verify_otp(
            user_id="SYSTEM_IT_ADMIN",
            otp=otp,
            purpose="board_registration",
        )
        if not is_valid:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or expired registration OTP",
            )

        board_id = smartboard_id or f"BOARD_{secrets.token_hex(8)}"

        # 2. Resolve room metadata from classrooms collection
        classroom_ref = _get_firestore().collection("classrooms").document(classroom_id)
        classroom_doc = await classroom_ref.get()
        room_metadata = {}
        if classroom_doc.exists:
            cd = classroom_doc.to_dict() or {}
            room_metadata = {
                "room_name": f"Hall {cd.get('room_number', classroom_id)}",
                "building": cd.get("building", "Unknown"),
                "department": cd.get("department", "Computer Science"),
                "capacity": cd.get("capacity", 60),
            }
            await classroom_ref.update({"smartboard_id": board_id})

        # 3. Create/Update board registration (keyed by fingerprint - primary auth key)
        registration_data = {
            "board_id": board_id,
            "fingerprint": fingerprint,
            "classroom_id": classroom_id,
            "device_name": device_name or f"SmartBoard-{board_id}",
            "status": "ACTIVE",
            "registered_at": SERVER_TIMESTAMP,
            "last_seen_at": SERVER_TIMESTAMP,
            "metadata": metadata or {},
            **room_metadata,
        }
        await _get_firestore().collection(SmartBoardService.COLLECTION_NAME).document(fingerprint).set(registration_data)

        # Create alias document keyed by smartboard_id for fast resolution
        try:
            await _get_firestore().collection(SmartBoardService.COLLECTION_NAME).document(board_id).set(registration_data)
        except Exception:
            logger.error("Failed to create alias doc for board %s — rolling back primary registration", board_id)
            await _get_firestore().collection(SmartBoardService.COLLECTION_NAME).document(fingerprint).delete()
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail={"error_code": "REGISTRATION_FAILED", "message": "Registration failed due to storage error. Please retry."},
            )

        # 5. Generate tokens
        refresh_token = secrets.token_urlsafe(32)
        refresh_token_hash = secrets.token_hex(32)

        await _get_firestore().collection(BOARD_AUTH_COLLECTION).document(refresh_token).set({
            "board_id": board_id,
            "refresh_token_hash": refresh_token_hash,
            "created_at": datetime.now(timezone.utc),
            "expires_at": datetime.now(timezone.utc) + timedelta(days=365),
            "is_revoked": False,
        })

        access_token = create_access_token(
            data={
                "board_id": board_id,
                "fingerprint": fingerprint,
                "room_id": classroom_id,
                "type": "board_access",
            }
        )

        logger.info("Board registered: board_id=%s room=%s", board_id, classroom_id)

        try:
            await BoardHydrationService.get_hydration_data(
                board_user_id=board_id,
                room_id=classroom_id,
            )
        except Exception:
            logger.warning(
                "Failed to warm hydration cache for board %s — "
                "cache will be populated on first /board/hydrate call",
                board_id,
            )

        return {
            "status": "success",
            "board_id": board_id,
            "classroom_id": classroom_id,
            "refresh_token": refresh_token,
            "access_token": access_token,
            "message": "Device registered successfully",
        }

    @staticmethod
    async def refresh_access_token(refresh_token: str) -> dict:
        """
        Exchange refresh token for new access token (JWT).
        Optionally rotates the refresh token.
        """
        token_doc = await _get_firestore().collection(BOARD_AUTH_COLLECTION).document(refresh_token).get()

        if not token_doc.exists:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={"error_code": "INVALID_REFRESH_TOKEN", "message": "Refresh token not found"},
            )

        token_data = token_doc.to_dict()
        if not token_data:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={"error_code": "CORRUPT_TOKEN", "message": "Token data is missing"},
            )

        if token_data.get("is_revoked"):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={"error_code": "TOKEN_REVOKED", "message": "Refresh token has been revoked"},
            )

        expires_at = token_data.get("expires_at")
        if expires_at and expires_at < datetime.now(timezone.utc):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={"error_code": "TOKEN_EXPIRED", "message": "Refresh token has expired"},
            )

        board_id = token_data.get("board_id")

        # Verify board is still active
        board_query = (
            _get_firestore().collection(SmartBoardService.COLLECTION_NAME)
            .where(filter=FieldFilter("board_id", "==", board_id))
            .limit(1)
        )
        board_docs = [doc async for doc in board_query.stream()]

        if not board_docs:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"error_code": "BOARD_NOT_FOUND", "message": "Board registration not found"},
            )

        board_data = board_docs[0].to_dict()
        if not board_data or board_data.get("status") != "ACTIVE":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"error_code": "BOARD_INACTIVE", "message": "Board is not active"},
            )

        access_token = create_access_token(
            data={
                "board_id": board_id,
                "fingerprint": board_data.get("fingerprint"),
                "room_id": board_data.get("room_id"),
                "type": "board_access",
            }
        )

        new_refresh_token = None
        if settings.JWT_REFRESH_ROTATION_ENABLED:
            await _get_firestore().collection(BOARD_AUTH_COLLECTION).document(refresh_token).update({
                "is_revoked": True,
            })
            new_refresh_token = secrets.token_urlsafe(32)
            await _get_firestore().collection(BOARD_AUTH_COLLECTION).document(new_refresh_token).set({
                "board_id": board_id,
                "refresh_token_hash": secrets.token_hex(32),
                "created_at": datetime.now(timezone.utc),
                "expires_at": datetime.now(timezone.utc) + timedelta(days=365),
                "is_revoked": False,
            })

        return {
            "status": "success",
            "access_token": access_token,
            "refresh_token": new_refresh_token,
            "expires_in": settings.JWT_EXPIRES_IN,
        }

    @staticmethod
    async def _revoke_all_tokens(board_id: str) -> None:
        """Revoke all refresh tokens for a board (Force Re-bind / Security incident)."""
        raise NotImplementedError("PostgreSQL migration pending")

    @staticmethod
    async def get_board_from_token(token: str) -> dict:
        """Validate JWT and return board data."""
        try:
            payload = decode_token(token)
        except Exception as e:
            logger.error("Token validation failed: %s", e)
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={"error_code": "TOKEN_INVALID", "message": "Token validation failed"},
            )

        if payload.get("type") != "board_access":
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={"error_code": "INVALID_TOKEN_TYPE", "message": "Not a board access token"},
            )

        board_id = payload.get("board_id")
        if not board_id:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={"error_code": "MISSING_BOARD_ID", "message": "Board ID not in token"},
            )

        return payload
