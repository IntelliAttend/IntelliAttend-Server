"""
Key Manager Service — QR secret key rotation with versioning & grace period.

Architecture:
  Keys are stored in Firestore configs/qr_key_manager and cached in Redis.
  The active key signs new QRs. During the grace window after rotation,
  deprecated keys are still accepted for HMAC verification so in-flight
  QRs and SmartBoard caches don't break.

  Firestore document structure (configs/qr_key_manager):
    {
      "v1": { "key": "<hex>", "created_at": <ms>, "status": "deprecated" },
      "v2": { "key": "<hex>", "created_at": <ms>, "status": "active" },
      "active_version": "v2",
      "rotated_at": <ms>,
      "grace_period_seconds": 3600
    }

  SmartBoard gets the active key at boot via GET /api/v1/board/qr-key.
  The student phone never sees the key — it can only verify format.
"""

import hashlib
import hmac
import json
from app.core.json_serializer import safe_json_dumps
import logging
import secrets
import time

from app.core.firebase import db
from app.core.redis import redis_client

logger = logging.getLogger(__name__)

CONFIG_COLLECTION = "configs"
CONFIG_DOC_ID = "qr_key_manager"
REDIS_CACHE_KEY = "qr_key_manager"
REDIS_CACHE_TTL = 300  # 5 minutes
GRACE_PERIOD_SECONDS = 3600  # 1 hour default


class KeyManagerService:
    _keys_cache: dict | None = None
    _cache_timestamp: float = 0

    @staticmethod
    async def _load_from_firestore() -> dict | None:
        try:
            doc = await db.collection(CONFIG_COLLECTION).document(CONFIG_DOC_ID).get()
            if doc.exists:
                return doc.to_dict()
        except Exception as e:
            logger.error("Failed to load QR key config from Firestore: %s", e)
        return None

    @staticmethod
    async def _load_from_redis() -> dict | None:
        if not redis_client:
            return None
        try:
            data = await redis_client.get(REDIS_CACHE_KEY)
            if data:
                return json.loads(data)
        except Exception as e:
            logger.debug("Redis cache miss for qr_key_manager: %s", e)
        return None

    @staticmethod
    async def _cache_to_redis(config: dict) -> None:
        if not redis_client:
            return
        try:
            await redis_client.setex(REDIS_CACHE_KEY, REDIS_CACHE_TTL, safe_json_dumps(config))
        except Exception as e:
            logger.debug("Failed to cache qr_key_manager to Redis: %s", e)

    @staticmethod
    async def _get_config() -> dict:
        now = time.time()
        if KeyManagerService._keys_cache and (now - KeyManagerService._cache_timestamp) < 30:
            return KeyManagerService._keys_cache

        config = await KeyManagerService._load_from_redis()
        if not config:
            config = await KeyManagerService._load_from_firestore()
            if config:
                await KeyManagerService._cache_to_redis(config)

        if not config:
            config = {"keys": {}, "active_version": None, "rotated_at": None, "grace_period_seconds": GRACE_PERIOD_SECONDS}

        KeyManagerService._keys_cache = config
        KeyManagerService._cache_timestamp = now
        return config

    @staticmethod
    async def get_active_key() -> tuple[str | None, str | None]:
        """Returns (key_value, version_id) for the currently active signing key."""
        config = await KeyManagerService._get_config()
        active_version = config.get("active_version")
        if not active_version:
            return None, None
        key_entry = config.get("keys", {}).get(active_version)
        if not key_entry:
            return None, None
        return key_entry.get("key"), active_version

    @staticmethod
    async def get_key(version: str) -> str | None:
        """Returns the key for a specific version."""
        config = await KeyManagerService._get_config()
        entry = config.get("keys", {}).get(version)
        return entry.get("key") if entry else None

    @staticmethod
    async def sign_hmac(payload: str) -> tuple[str, str] | None:
        """Sign payload with the active key. Returns (hex_signature, version)."""
        key_value, version = await KeyManagerService.get_active_key()
        if not key_value:
            return None
        sig = hmac.new(key_value.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()
        return sig, version

    @staticmethod
    async def verify_hmac(payload: str, signature: str) -> tuple[bool, str | None]:
        """Verify HMAC across all active + deprecated keys during grace period.

        Returns (is_valid, version_that_matched).

        Strategy:
          1. Try active version first (fast path).
          2. If mismatch, try all deprecated keys whose age is within grace window.
          3. If still no match, reject.
        """
        config = await KeyManagerService._get_config()
        active_version = config.get("active_version")
        grace_seconds = config.get("grace_period_seconds", GRACE_PERIOD_SECONDS)
        now_ms = int(time.time() * 1000)
        keys = config.get("keys", {})

        try_all = []

        if active_version and active_version in keys:
            try_all.append((active_version, keys[active_version].get("key")))

        for ver, entry in keys.items():
            if ver == active_version:
                continue
            created_at = entry.get("created_at", 0)
            age_seconds = (now_ms - created_at) / 1000 if created_at else 0
            if age_seconds < grace_seconds:
                try_all.append((ver, entry.get("key")))

        for ver, key_value in try_all:
            if not key_value:
                continue
            computed = hmac.new(key_value.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()
            if hmac.compare_digest(computed, signature):
                if ver != active_version:
                    logger.info("HMAC verified with deprecated key %s (active=%s)", ver, active_version)
                return True, ver

        return False, None

    @staticmethod
    async def rotate_key() -> dict:
        """Generate a new key, set it as active, deprecate the old one.

        Returns the updated config dict.
        """
        new_key = secrets.token_hex(32)
        now_ms = int(time.time() * 1000)

        config = await KeyManagerService._get_config()
        keys = config.get("keys", {})
        active_version = config.get("active_version")

        if active_version and active_version in keys:
            keys[active_version]["status"] = "deprecated"

        new_version = "v1"
        if keys:
            existing_numbers = []
            for k in keys:
                if k.startswith("v") and k[1:].isdigit():
                    existing_numbers.append(int(k[1:]))
            next_num = max(existing_numbers) + 1 if existing_numbers else 1
            new_version = f"v{next_num}"

        keys[new_version] = {
            "key": new_key,
            "created_at": now_ms,
            "status": "active",
        }

        config["keys"] = keys
        config["active_version"] = new_version
        config["rotated_at"] = now_ms
        config["grace_period_seconds"] = config.get("grace_period_seconds", GRACE_PERIOD_SECONDS)

        try:
            await db.collection(CONFIG_COLLECTION).document(CONFIG_DOC_ID).set(config)
            await KeyManagerService._cache_to_redis(config)
            KeyManagerService._keys_cache = config
            KeyManagerService._cache_timestamp = time.time()
            logger.info("QR key rotated: new=%s old=%s", new_version, active_version or "none")
        except Exception as e:
            logger.error("Failed to persist rotated QR keys: %s", e)
            raise

        return config

    @staticmethod
    async def get_key_status() -> dict:
        """Return key status summary (without exposing the actual key values)."""
        config = await KeyManagerService._get_config()
        keys = config.get("keys", {})
        summary = {}
        for ver, entry in keys.items():
            summary[ver] = {
                "created_at": entry.get("created_at"),
                "status": entry.get("status"),
                "age_hours": round((time.time() * 1000 - entry.get("created_at", 0)) / 3600000, 2) if entry.get("created_at") else None,
            }
        return {
            "active_version": config.get("active_version"),
            "rotated_at": config.get("rotated_at"),
            "grace_period_seconds": config.get("grace_period_seconds", GRACE_PERIOD_SECONDS),
            "key_count": len(keys),
            "versions": summary,
        }
