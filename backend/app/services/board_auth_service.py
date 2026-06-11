"""
SmartBoard Authentication Service - JWT + Refresh Token Implementation
Implements Section 3 of SECURE_AUTH_ARCHITECTURE.md
"""

import logging
import secrets
from datetime import datetime, timedelta

from fastapi import HTTPException, status

from app.core.config import settings
from app.core.firebase import SERVER_TIMESTAMP, db
from app.core.security import create_access_token, decode_token
from app.schemas.board_auth_schema import BoardRegisterRequest, BoardTokenData

logger = logging.getLogger(__name__)

# Collection for storing refresh tokens
BOARD_AUTH_COLLECTION = "board_auth_tokens"


class BoardAuthService:
    """
    Handles SmartBoard authentication with JWT + Refresh Tokens.
    Replaces static hardware fingerprint authentication.
    """

    @staticmethod
    async def register_board_with_otp(
        fingerprint: str,
        otp: str,
        classroom_id: str,
        device_name: str = None,
        metadata: dict = None
    ) -> dict:
        """
        Register a SmartBoard with OTP verification.
        Implements "Force Re-bind" logic: If fingerprint already registered,
        overwrite old registration and revoke all old tokens.
        """
        from app.services.otp_service import OTPService
        from app.services.smartboard_service import SmartBoardService

        # 1. Verify OTP
        is_valid = await OTPService.verify_otp(
            user_id="SYSTEM_IT_ADMIN",
            otp=otp,
            purpose="board_registration"
        )

        if not is_valid:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or expired registration OTP"
            )

        # 2. Check for existing registration (Force Re-bind logic)
        board_ref = db.collection(SmartBoardService.COLLECTION_NAME).document(fingerprint)
        board_doc = await board_ref.get()

        board_id = None
        if board_doc.exists:
            old_data = board_doc.to_dict()
            board_id = old_data.get("board_id")
            
            # Revoke all old refresh tokens for this board
            if board_id:
                await BoardAuthService.revoke_all_tokens(board_id)
                logger.warning(
                    f"🔄 Force Re-bind: Revoked old tokens for fingerprint {fingerprint[:8]}"
                )

        # 3. Generate new Board ID if not exists
        if not board_id:
            board_id = f"BOARD_{secrets.token_hex(8)}"

        # 4. Create/Update board registration
        registration_data = {
            "board_id": board_id,
            "fingerprint": fingerprint,
            "room_id": classroom_id,
            "device_name": device_name or f"SmartBoard-{classroom_id}",
            "status": "ACTIVE",
            "registered_at": SERVER_TIMESTAMP,
            "last_seen_at": SERVER_TIMESTAMP,
            "metadata": metadata or {},
        }

        await board_ref.set(registration_data)

        # Also update classroom reference
        classroom_ref = db.collection("classrooms").document(classroom_id)
        classroom_doc = await classroom_ref.get()
        if classroom_doc.exists:
            await classroom_ref.update({"smartboard_id": board_id})

        # 5. Generate Refresh Token
        refresh_token = secrets.token_urlsafe(32)
        refresh_token_hash = secrets.token_hex(32)  # In production, use proper hashing

        # Store refresh token
        token_doc = {
            "board_id": board_id,
            "refresh_token_hash": refresh_token_hash,
            "created_at": datetime.utcnow(),
            "expires_at": datetime.utcnow() + timedelta(days=365),  # Long-lived
            "is_revoked": False,
        }

        await db.collection(BOARD_AUTH_COLLECTION).document(refresh_token).set(token_doc)

        # 6. Generate Access Token (JWT)
        access_token = create_access_token(
            data={
                "board_id": board_id,
                "fingerprint": fingerprint,
                "room_id": classroom_id,
                "type": "board_access",
            }
        )

        logger.info(f"✅ Board registered: {board_id} for room {classroom_id}")

        return {
            "status": "success",
            "board_id": board_id,
            "refresh_token": refresh_token,
            "access_token": access_token,
            "message": "Device registered successfully"
        }

    @staticmethod
    async def refresh_access_token(refresh_token: str) -> dict:
        """
        Exchange refresh token for new access token (JWT).
        Optionally rotate refresh token.
        """
        # 1. Look up refresh token
        token_doc = await db.collection(BOARD_AUTH_COLLECTION).document(refresh_token).get()

        if not token_doc.exists:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={"error_code": "INVALID_REFRESH_TOKEN", "message": "Refresh token not found"}
            )

        token_data = token_doc.to_dict()

        # 2. Check if revoked
        if token_data.get("is_revoked"):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={"error_code": "TOKEN_REVOKED", "message": "Refresh token has been revoked"}
            )

        # 3. Check expiry
        expires_at = token_data.get("expires_at")
        if expires_at and expires_at < datetime.utcnow():
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={"error_code": "TOKEN_EXPIRED", "message": "Refresh token has expired"}
            )

        board_id = token_data.get("board_id")

        # 4. Verify board is still active
        from app.services.smartboard_service import SmartBoardService

        board_query = (
            db.collection(SmartBoardService.COLLECTION_NAME)
            .where("board_id", "==", board_id)
            .limit(1)
        )
        board_docs = [doc async for doc in board_query.stream()]

        if not board_docs:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"error_code": "BOARD_NOT_FOUND", "message": "Board registration not found"}
            )

        board_data = board_docs[0].to_dict()
        if board_data.get("status") != "ACTIVE":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"error_code": "BOARD_INACTIVE", "message": "Board is not active"}
            )

        # 5. Generate new Access Token
        access_token = create_access_token(
            data={
                "board_id": board_id,
                "fingerprint": board_data.get("fingerprint"),
                "room_id": board_data.get("room_id"),
                "type": "board_access",
            }
        )

        # 6. Optional: Rotate refresh token
        new_refresh_token = None
        if settings.JWT_REFRESH_ROTATION_ENABLED:
            # Revoke old token
            await db.collection(BOARD_AUTH_COLLECTION).document(refresh_token).update({
                "is_revoked": True
            })

            # Generate new refresh token
            new_refresh_token = secrets.token_urlsafe(32)
            new_token_doc = {
                "board_id": board_id,
                "refresh_token_hash": secrets.token_hex(32),
                "created_at": datetime.utcnow(),
                "expires_at": datetime.utcnow() + timedelta(days=365),
                "is_revoked": False,
            }
            await db.collection(BOARD_AUTH_COLLECTION).document(new_refresh_token).set(new_token_doc)

        return {
            "status": "success",
            "access_token": access_token,
            "refresh_token": new_refresh_token,
            "expires_in": settings.JWT_EXPIRES_IN,
        }

    @staticmethod
    async def revoke_all_tokens(board_id: str) -> bool:
        """
        Revoke all refresh tokens for a board (Force Re-bind / Security incident).
        """
        tokens_query = (
            db.collection(BOARD_AUTH_COLLECTION)
            .where("board_id", "==", board_id)
            .where("is_revoked", "==", False)
        )

        async for doc in tokens_query.stream():
            await doc.reference.update({"is_revoked": True})

        logger.info(f"🚨 Revoked all tokens for board {board_id}")
        return True

    @staticmethod
    async def get_board_from_token(token: str) -> dict:
        """
        Validate JWT and return board data.
        """
        try:
            payload = decode_token(token)
            
            if payload.get("type") != "board_access":
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail={"error_code": "INVALID_TOKEN_TYPE", "message": "Not a board access token"}
                )

            board_id = payload.get("board_id")
            if not board_id:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail={"error_code": "MISSING_BOARD_ID", "message": "Board ID not in token"}
                )

            return payload

        except HTTPException:
            raise
        except Exception as e:
            logger.error(f"Token validation failed: {e}")
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={"error_code": "TOKEN_INVALID", "message": "Token validation failed"}
            )
