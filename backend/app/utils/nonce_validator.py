import logging
import time

from fastapi import HTTPException, status

from app.repositories.nonce_repository import NonceRepository

logger = logging.getLogger(__name__)


class NonceValidator:
    """
    Validates anti-replay nonces for high-integrity mobile submissions.
    Format: [ROLL]_[TIMESTAMP]_[UUID]
    """

    @staticmethod
    async def validate_integrity_nonce(nonce: str, current_roll: str) -> bool:
        """
        Parses and validates the integrity nonce.

        Requirements:
        1. Format check: ROLL_TIMESTAMP_UUID
        2. Roll match: Must match the authenticated student
        3. Time tolerance: Timestamp must be within 60 seconds of server time
        4. Replay protection: UUID must not have been used in the last 60 seconds
        """
        if not nonce:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"error_code": "INVALID_NONCE", "message": "Integrity nonce is required"},
            )

        parts = nonce.split("_")
        if len(parts) < 3:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={
                    "error_code": "INVALID_NONCE_FORMAT",
                    "message": "Nonce must be in format [ROLL]_[TIMESTAMP]_[UUID]",
                },
            )

        roll, timestamp_str, uuid = parts[0], parts[1], "_".join(parts[2:])

        # 1. Roll Match
        if roll.lower() != current_roll.lower():
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "error_code": "NONCE_IDENTITY_MISMATCH",
                    "message": "Nonce roll number does not match authenticated user",
                },
            )

        # 2. Time Tolerance (60 seconds)
        try:
            # Timestamp can be in seconds or milliseconds
            nonce_ts = int(timestamp_str)
            if (
                nonce_ts > 2000000000
            ):  # Heuristic: if > year 2033 in seconds, it's probably milliseconds
                nonce_ts = nonce_ts / 1000

            server_ts = time.time()
            if abs(server_ts - nonce_ts) > 60:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={
                        "error_code": "NONCE_EXPIRED",
                        "message": "Security token has expired (60s tolerance)",
                    },
                )
        except ValueError:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={
                    "error_code": "INVALID_NONCE_TIME",
                    "message": "Invalid timestamp in nonce",
                },
            )

        # 3. Replay Protection (UUID Check)
        nonce_repo = NonceRepository()
        if await nonce_repo.is_nonce_used(uuid, "play_integrity"):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "error_code": "REPLAY_ATTACK",
                    "message": "Security token already used (Replay detected)",
                },
            )

        # Mark used
        await nonce_repo.mark_nonce_used(uuid, "play_integrity")
        return True
