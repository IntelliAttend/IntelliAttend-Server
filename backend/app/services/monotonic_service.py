"""
Monotonic Clock Verification Service — Gate 2 (Hardware Time Proof)

Architecture:
  At enrollment, the server records an anchor that binds the device's monotonic
  clock to the server's wall clock:
    anchor = (server_time_anchor_ms, monotonic_anchor_ms, platform, reboot_seq)

  On each scan, the device sends its current monotonic clock value and reboot_seq.
  The server computes the expected wall-clock time:
    expected_server_time = server_time_anchor + (monotonic_now - monotonic_anchor)
  and compares it to the actual ingress time (or client_timestamp_ms for offline).

  Drift tolerance is platform-aware:
    - Android: ±5 seconds (SystemClock.elapsedRealtime() is highly stable)
    - iOS:    ±15 seconds (mach_absolute_time() can drift more)

  Reboot detection: if monotonic_now < last_monotonic_seen, the device rebooted.

  CRITICAL RULE: A rebooted device MUST re-anchor via a live API call.
  An offline scan that reports a reboot is REJECTED because:
    - The monotonic clock resets to 0 on reboot.
    - Without a live server connection, we cannot know if the device
      rebooted 5 seconds ago or 5 days ago.
    - A hacker can spoof monotonic_now=10000 and the server has no way
      to verify the actual wall-clock time.
  Only live (was_offline=False) requests can safely establish a new anchor.
"""

import logging
import time
from typing import Any

from app.core.config import settings
from app.core.firebase import db
from app.core import redis as redis_core

logger = logging.getLogger(__name__)

KEYSTORE_COLLECTION = "keystores"
MONOTONIC_CACHE_PREFIX = "monotonic:anchor:"


class MonotonicService:

    @staticmethod
    def _tolerance_ms(platform: str, was_offline: bool = False) -> float:
        if platform == "ios":
            base = settings.MONOTONIC_DRIFT_TOLERANCE_IOS_SECONDS * 1000
        else:
            base = settings.MONOTONIC_DRIFT_TOLERANCE_ANDROID_SECONDS * 1000
        if was_offline:
            base *= settings.MONOTONIC_OFFLINE_DRIFT_MULTIPLIER
        return base

    @staticmethod
    async def get_anchor(roll_number: str) -> dict[str, Any] | None:
        key = f"{MONOTONIC_CACHE_PREFIX}{roll_number}"
        if redis_core.redis_client:
            try:
                import json
                cached = await redis_core.redis_client.get(key)
                if cached:
                    return json.loads(cached)
            except Exception:
                pass

        doc = await db.collection(KEYSTORE_COLLECTION).document(roll_number).get()
        if not doc.exists:
            return None

        data = doc.to_dict()
        anchor = data.get("monotonic_anchor")
        if not anchor:
            return None

        if redis_core.redis_client:
            try:
                import json
                await redis_core.redis_client.set(key, json.dumps(anchor), ex=86400)
            except Exception:
                pass

        return anchor

    @staticmethod
    async def update_anchor(roll_number: str, anchor: dict[str, Any]) -> None:
        await db.collection(KEYSTORE_COLLECTION).document(roll_number).update(
            {"monotonic_anchor": anchor}
        )
        if redis_core.redis_client:
            try:
                import json
                await redis_core.redis_client.set(
                    f"{MONOTONIC_CACHE_PREFIX}{roll_number}",
                    json.dumps(anchor),
                    ex=86400,
                )
            except Exception:
                pass

    @staticmethod
    async def verify(
        roll_number: str,
        monotonic_timestamp_ms: int,
        reboot_seq: int,
        platform: str,
        ingress_time_ms: int,
        client_timestamp_ms: int | None = None,
        was_offline: bool = False,
    ) -> dict[str, Any]:
        result = {
            "valid": True,
            "drift_ms": 0.0,
            "tolerance_ms": MonotonicService._tolerance_ms(platform, was_offline),
            "reboot_detected": False,
            "message": "",
        }

        anchor = await MonotonicService.get_anchor(roll_number)
        if anchor is None:
            result["valid"] = False
            result["message"] = "No monotonic anchor found — enroll keystore first"
            return result

        last_seen = anchor.get("last_monotonic_seen", 0)
        anchor_reboot_seq = anchor.get("reboot_seq", 0)

        if monotonic_timestamp_ms < last_seen:
            result["reboot_detected"] = True
            if was_offline:
                result["valid"] = False
                result["message"] = (
                    "Device rebooted while offline. "
                    "Cannot trust monotonic clock without live re-anchor. "
                    "Connect to the internet and scan again."
                )
                return result
            now_ms = int(time.time() * 1000)
            anchor["server_time_anchor_ms"] = now_ms
            anchor["monotonic_anchor_ms"] = monotonic_timestamp_ms
            anchor["reboot_seq"] = anchor_reboot_seq + 1
            anchor["last_monotonic_seen"] = monotonic_timestamp_ms
            await MonotonicService.update_anchor(roll_number, anchor)
            result["message"] = "Device rebooted — anchor refreshed via live API"
            return result

        if monotonic_timestamp_ms > last_seen:
            anchor["last_monotonic_seen"] = monotonic_timestamp_ms

        server_anchor = anchor["server_time_anchor_ms"]
        mono_anchor = anchor["monotonic_anchor_ms"]

        time_source = client_timestamp_ms if was_offline else ingress_time_ms

        expected_server_time = server_anchor + (monotonic_timestamp_ms - mono_anchor)
        drift = abs(time_source - expected_server_time)

        result["drift_ms"] = drift

        if drift > result["tolerance_ms"]:
            result["valid"] = False
            result["message"] = (
                f"Monotonic clock drift exceeded tolerance: "
                f"{drift:.0f}ms > {result['tolerance_ms']:.0f}ms"
            )
        else:
            result["valid"] = True
            result["message"] = f"Monotonic clock drift within tolerance: {drift:.0f}ms"

        await MonotonicService.update_anchor(roll_number, anchor)

        return result
