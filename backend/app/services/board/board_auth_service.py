"""
SmartBoard Authentication Service — JWT validation only.
Board registration and token management migrated to PostgreSQL.
"""

import logging

from fastapi import HTTPException, status

from app.core.security import create_access_token, decode_token

logger = logging.getLogger(__name__)


class BoardAuthService:
    """
    Handles SmartBoard JWT validation.
    Board registration and refresh token management pending PostgreSQL migration.
    """

    @staticmethod
    async def register_board_with_otp(**kwargs) -> dict:
        """DEPRECATED — PostgreSQL migration pending."""
        raise NotImplementedError(
            "PostgreSQL migration pending — use admin panel to register boards"
        )

    @staticmethod
    async def refresh_access_token(refresh_token: str) -> dict:
        """DEPRECATED — PostgreSQL migration pending."""
        raise NotImplementedError("PostgreSQL migration pending")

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
