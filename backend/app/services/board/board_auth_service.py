"""
SmartBoard Authentication Service — JWT validation only.
"""

import logging

from fastapi import HTTPException, status

from app.core.security import decode_token

logger = logging.getLogger(__name__)


class BoardAuthService:
    """Handles SmartBoard JWT validation."""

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
