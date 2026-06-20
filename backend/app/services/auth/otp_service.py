"""
OTP Service - Generates and verifies 6-digit PINs using Redis-only storage.
Zero Firestore cost. Auto-expires via TTL.
"""

import json
import logging
from datetime import datetime
import secrets
import string

from app.core import redis as redis_module
from app.utils.email_utils import send_otp_email

logger = logging.getLogger(__name__)


class OTPService:
    REDIS_PREFIX = "otp:auth:"
    OTP_TTL_SECONDS = 300
    MAX_ATTEMPTS = 3

    @staticmethod
    def _get_client():
        """Lazy-access redis_client to always pick up the live reference."""
        client = redis_module.redis_client
        if client is None:
            raise RuntimeError("Redis client is not initialized")
        return client

    @staticmethod
    async def generate_otp(user_id: str, email: str, purpose: str = "password_reset") -> str:
        otp = "".join(secrets.choice(string.digits) for _ in range(6))

        redis_key = f"{OTPService.REDIS_PREFIX}{purpose}:{user_id}"
        payload = json.dumps({"otp": otp, "attempts": 0})

        client = OTPService._get_client()
        await client.setex(redis_key, OTPService.OTP_TTL_SECONDS, payload)

        subject_map = {
            "password_reset": "IntelliAttend - Password Reset PIN",
            "registration": "IntelliAttend - Device Registration PIN",
            "board_registration": "IntelliAttend - SmartBoard Hardware Registration PIN",
            "mfa": "IntelliAttend - Security Login PIN",
        }
        subject = subject_map.get(purpose, "IntelliAttend - Security PIN")

        import asyncio
        asyncio.create_task(send_otp_email(email, otp, subject))

        logger.info("OTP generated for %s (%s, purpose=%s)", user_id, email, purpose)
        return otp

    @staticmethod
    async def verify_otp(user_id: str, otp: str, purpose: str = "password_reset",
                         consume: bool = True) -> bool:
        redis_key = f"{OTPService.REDIS_PREFIX}{purpose}:{user_id}"
        client = OTPService._get_client()
        raw = await client.get(redis_key)

        if not raw:
            return False

        data = json.loads(raw)

        if data.get("attempts", 0) >= OTPService.MAX_ATTEMPTS:
            await client.delete(redis_key)
            return False

        if data["otp"] != otp:
            data["attempts"] += 1
            await client.set(redis_key, json.dumps(data), keepttl=True)
            return False

        if consume:
            await client.delete(redis_key)
        else:
            data["verified"] = True
            data["verified_at"] = datetime.utcnow().isoformat()
            await client.set(redis_key, json.dumps(data), keepttl=True)
        return True

    @staticmethod
    async def consume_otp(user_id: str, purpose: str = "board_registration") -> bool:
        redis_key = f"{OTPService.REDIS_PREFIX}{purpose}:{user_id}"
        client = OTPService._get_client()
        deleted = await client.delete(redis_key)
        return deleted > 0
