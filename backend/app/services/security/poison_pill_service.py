"""
Poison Pill Service — Anti-Tamper Self-Destruct Protocol

Architecture:
  When the mobile app detects tampering (root access, Frida hooking, invalid
  APK signature), it initiates "Scorched Earth":

    1. Sign the pill payload with the hardware-backed keystore key
       (BEFORE burning the keys).
    2. Write the signed pill to the offline Hive queue.
    3. Burn the keystore keys (delete private key).
    4. Revoke the Firebase Auth JWT locally.

  On reconnect, the pill is the FIRST payload sent from the queue (it has
  priority over attendance data). The server verifies the signature using
  the enrolled public key (which was NOT burned — only the mobile deleted
  its private key). On success:

    - Account status → LOCKED
    - Device flagged as compromised
    - All Firebase tokens revoked
    - All queued attendance scans from this device rejected with COMPROMISED
    - Admin notified

  The pill endpoint accepts requests WITHOUT a valid JWT because the client
  just revoked its own token. Authentication is via the ECDSA signature
  against the enrolled public key.
"""

import logging
import time

from app.core.config import settings
from app.core.firebase import SERVER_TIMESTAMP, db
from app.core.redis import redis_client
from app.services.security.keystore_service import KeystoreService

logger = logging.getLogger(__name__)

COMPROMISED_DEVICES_COLLECTION = "compromised_devices"
PILL_RATE_LIMIT_PREFIX = "pill:rate:"


class PoisonPillService:

    @staticmethod
    async def process_pill(
        roll_number: str,
        device_id: str,
        reason: str,
        monotonic_timestamp_ms: int,
        nonce_or_pill_id: str,
        signature_hex: str,
    ) -> dict:
        rate_key = f"{PILL_RATE_LIMIT_PREFIX}{device_id}"
        if redis_client:
            already_reported = await redis_client.get(rate_key)
            if already_reported:
                return {
                    "status": "already_processed",
                    "message": "Compromised device already reported within rate limit window.",
                }

        sig_valid = await KeystoreService.verify_pill_signature(
            roll_number=roll_number,
            device_id=device_id,
            reason=reason,
            monotonic_timestamp_ms=monotonic_timestamp_ms,
            nonce_or_pill_id=nonce_or_pill_id,
            signature_hex=signature_hex,
        )

        if not sig_valid:
            logger.warning(
                "Poison pill signature INVALID for roll=%s device=%s",
                roll_number, device_id,
            )
            return {
                "status": "rejected",
                "message": "Pill signature invalid — not from the enrolled device.",
            }

        now_ms = int(time.time() * 1000)
        pill_record = {
            "roll_number": roll_number,
            "device_id": device_id,
            "reason": reason,
            "monotonic_timestamp_ms": monotonic_timestamp_ms,
            "nonce_or_pill_id": nonce_or_pill_id,
            "signature_hex": signature_hex,
            "received_at": now_ms,
            "received_at_ts": SERVER_TIMESTAMP,
            "status": "PROCESSED",
        }

        await db.collection(COMPROMISED_DEVICES_COLLECTION).document(
            f"{roll_number}_{device_id}"
        ).set(pill_record)

        await PoisonPillService._lock_account(roll_number, device_id, reason)

        if redis_client:
            pill_ttl = settings.POISON_PILL_RATE_LIMIT_HOURS * 3600
            await redis_client.set(rate_key, "1", ex=pill_ttl)

        logger.warning(
            "POISON PILL PROCESSED: roll=%s device=%s reason=%s",
            roll_number, device_id, reason,
        )

        return {
            "status": "accepted",
            "message": "Compromised device reported. Account locked.",
        }

    @staticmethod
    async def _lock_account(roll_number: str, device_id: str, reason: str) -> None:
        try:
            user_ref = db.collection("users").document(roll_number)
            user_doc = await user_ref.get()

            if user_doc.exists:
                await user_ref.update(
                    {
                        "account_status": "LOCKED",
                        "device_compromised": True,
                        "compromised_at": SERVER_TIMESTAMP,
                        "compromised_reason": reason,
                        "compromised_device_id": device_id,
                        "updated_at": SERVER_TIMESTAMP,
                    }
                )
                logger.warning("Account LOCKED for roll=%s due to poison pill", roll_number)

            from app.services.auth.token_blacklist_service import TokenBlacklistService
            user_data = user_doc.to_dict() if user_doc.exists else {}
            uid = user_data.get("firebase_uid")
            if uid:
                await TokenBlacklistService.revoke_all_user_tokens(
                    uid=uid, ttl_seconds=settings.JWT_EXPIRES_IN
                )
                logger.warning("Tokens revoked for uid=%s due to poison pill", uid)

        except Exception as e:
            logger.error("Failed to lock account for roll=%s: %s", roll_number, e)

    @staticmethod
    async def is_device_compromised(device_id: str) -> bool:
        if redis_client:
            rate_key = f"{PILL_RATE_LIMIT_PREFIX}{device_id}"
            try:
                exists = await redis_client.exists(rate_key)
                if exists:
                    return True
            except Exception:
                pass
        return False
