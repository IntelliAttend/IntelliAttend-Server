"""
Monotonic Clock Verification Service — Gate 2 (Hardware Time Proof)

Architecture:
  At enrollment, the server records an anchor that binds the device's monotonic
  clock to the server's OWN monotonic clock:
    anchor = (server_time_anchor_ms, server_monotonic_anchor_ms,
              monotonic_anchor_ms, platform, reboot_seq)

  On each scan, the device sends its current monotonic clock value and reboot_seq.
  The server computes elapsed time on BOTH sides using monotonic sources:
    server_elapsed  = server_monotonic_now - server_monotonic_anchor
    device_elapsed  = monotonic_now - monotonic_anchor
    drift           = abs(server_elapsed - device_elapsed)

  Because both sides use monotonic clocks, NTP adjustments on the server do NOT
  affect drift calculations. The wall-clock anchor (server_time_anchor_ms) is
  kept for human-readable audit/logging only.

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
DRIFT_HISTORY_PREFIX = "monotonic:drift:"
DRIFT_HISTORY_MAX_SAMPLES = 20
DRIFT_TREND_MIN_SAMPLES = 5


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
    async def _record_drift(roll_number: str, drift_ms: float) -> None:
        if not redis_core.redis_client:
            return
        key = f"{DRIFT_HISTORY_PREFIX}{roll_number}"
        score = time.monotonic_ns()
        try:
            await redis_core.redis_client.zadd(key, {drift_ms: score})
            await redis_core.redis_client.zremrangebyrank(key, 0, -(DRIFT_HISTORY_MAX_SAMPLES + 1))
            await redis_core.redis_client.expire(key, 86400)
        except Exception:
            pass

    @staticmethod
    async def _analyze_drift_trend(
        roll_number: str, current_drift_ms: float,
    ) -> dict[str, Any]:
        result: dict[str, Any] = {
            "mean_ms": 0.0,
            "std_ms": 0.0,
            "slope_ms_per_scan": 0.0,
            "flags": [],
        }
        if not redis_core.redis_client:
            return result
        key = f"{DRIFT_HISTORY_PREFIX}{roll_number}"
        try:
            drifts_str: list[str] = await redis_core.redis_client.zrange(key, 0, -1)
            if not drifts_str:
                return result
            drifts = [float(d) for d in drifts_str]
            n = len(drifts)
            mean = sum(drifts) / n
            variance = sum((d - mean) ** 2 for d in drifts) / n
            std = variance ** 0.5
            result["mean_ms"] = round(mean, 1)
            result["std_ms"] = round(std, 1)

            recent = drifts[-min(5, n):]
            if len(recent) >= 3:
                x = list(range(len(recent)))
                y = recent
                x_mean = sum(x) / len(x)
                y_mean = sum(y) / len(y)
                num = sum((xi - x_mean) * (yi - y_mean) for xi, yi in zip(x, y))
                den = sum((xi - x_mean) ** 2 for xi in x)
                slope = num / den if den != 0 else 0.0
                result["slope_ms_per_scan"] = round(slope, 2)

                if len(recent) >= 3 and all(recent[i] < recent[i + 1] for i in range(len(recent) - 1)):
                    result["flags"].append("drift_increasing")

            if mean > 100 and current_drift_ms > 2 * mean:
                result["flags"].append("drift_spike")

            if mean > 50 and std > 0.3 * mean:
                result["flags"].append("drift_noisy")

        except Exception:
            pass
        return result

    @staticmethod
    async def get_anchor(roll_number: str) -> dict[str, Any] | None:
        key = f"{MONOTONIC_CACHE_PREFIX}{roll_number}"
        if redis_core.redis_client:
            try:
                from app.core.json_serializer import safe_json_dumps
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
                from app.core.json_serializer import safe_json_dumps
                await redis_core.redis_client.set(key, safe_json_dumps(anchor), ex=86400)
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
                from app.core.json_serializer import safe_json_dumps
                await redis_core.redis_client.set(
                    f"{MONOTONIC_CACHE_PREFIX}{roll_number}",
                    safe_json_dumps(anchor),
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
            "trend": {
                "mean_ms": 0.0,
                "std_ms": 0.0,
                "slope_ms_per_scan": 0.0,
                "flags": [],
            },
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
            server_mono_now = int(time.monotonic_ns() // 1_000_000)
            anchor["server_time_anchor_ms"] = now_ms
            anchor["server_monotonic_anchor_ms"] = server_mono_now
            anchor["monotonic_anchor_ms"] = monotonic_timestamp_ms
            anchor["reboot_seq"] = anchor_reboot_seq + 1
            anchor["last_monotonic_seen"] = monotonic_timestamp_ms
            anchor["last_server_mono_seen"] = server_mono_now
            await MonotonicService.update_anchor(roll_number, anchor)
            result["message"] = "Device rebooted — anchor refreshed via live API"
            return result

        if monotonic_timestamp_ms > last_seen:
            anchor["last_monotonic_seen"] = monotonic_timestamp_ms

        server_mono_now = int(time.monotonic_ns() // 1_000_000)

        # ── Rate-of-change anomaly detection ──────────────────────────────
        # Compute the ratio of device clock rate to server clock rate since
        # the last scan.  A ratio near 1.0 means the device clock is running
        # at the correct speed.  Deviations indicate clock scaling issues
        # (e.g. VM timer coalescing, thermal throttling, tamper).
        # We skip the first scan after enrollment (no previous interval).
        rate_ratio = 1.0
        last_server_mono_seen = anchor.get("last_server_mono_seen")
        if last_server_mono_seen is not None and last_seen > 0:
            server_interval = server_mono_now - last_server_mono_seen
            device_interval = monotonic_timestamp_ms - last_seen
            if server_interval > 0:
                rate_ratio = device_interval / server_interval
        result["rate_ratio"] = round(rate_ratio, 4)

        # Rate flags collected for unified consumer handling in trend.flags
        rate_flags = []
        if rate_ratio > 1.05:
            rate_flags.append("rate_fast")
        elif rate_ratio < 0.95:
            rate_flags.append("rate_slow")

        # ── Drift computation: monotonic-vs-monotonic (preferred) ──────────
        # server_monotonic_anchor_ms was added in the v2 anchor schema.
        # Legacy anchors only have server_time_anchor_ms (wall clock).
        # We prefer the monotonic-vs-monotonic path because it is immune to
        # NTP-induced server clock jumps. Fall back to wall-clock comparison
        # for anchors enrolled before this schema migration.
        server_mono_anchor = anchor.get("server_monotonic_anchor_ms")
        if server_mono_anchor is not None:
            mono_anchor = anchor["monotonic_anchor_ms"]

            server_elapsed = server_mono_now - server_mono_anchor
            device_elapsed = monotonic_timestamp_ms - mono_anchor
            drift = abs(server_elapsed - device_elapsed)
            result["drift_ms"] = drift
        else:
            # ── Legacy fallback: wall-clock comparison ────────────────────
            server_anchor = anchor["server_time_anchor_ms"]
            mono_anchor = anchor["monotonic_anchor_ms"]

            time_source = client_timestamp_ms if was_offline else ingress_time_ms
            expected_server_time = server_anchor + (monotonic_timestamp_ms - mono_anchor)
            drift = abs(time_source - expected_server_time)
            result["drift_ms"] = drift

            logger.warning(
                "Legacy anchor (no server_monotonic_anchor_ms) for %s — "
                "drift calc uses wall clock, vulnerable to NTP jitter",
                roll_number,
            )

        # ── Drift history & trend analysis ─────────────────────────────────
        await MonotonicService._record_drift(roll_number, drift)
        trend = await MonotonicService._analyze_drift_trend(roll_number, drift)
        trend["flags"].extend(rate_flags)
        result["trend"] = trend

        # ── Verdict: pass / soft_fail / hard_reject ──────────────────────
        # soft_fail bridges the gap between "definitely OK" and "definitely
        # tampered".  The scan proceeds but the caller should flag it.
        soft_fail_threshold = result["tolerance_ms"] * settings.MONOTONIC_DRIFT_SOFT_FAIL_MULTIPLIER
        if drift > soft_fail_threshold:
            result["valid"] = False
            result["verdict"] = "hard_reject"
            result["message"] = (
                f"Monotonic clock drift exceeded hard limit: "
                f"{drift:.0f}ms > {soft_fail_threshold:.0f}ms"
            )
        elif drift > result["tolerance_ms"]:
            result["valid"] = True
            result["verdict"] = "soft_fail"
            result["message"] = (
                f"Monotonic clock drift exceeded tolerance "
                f"({drift:.0f}ms > {result['tolerance_ms']:.0f}ms) "
                f"but within soft-fail threshold — scan flagged"
            )
            anchor["last_server_mono_seen"] = server_mono_now
            await MonotonicService.update_anchor(roll_number, anchor)
        else:
            result["valid"] = True
            result["verdict"] = "pass"
            result["message"] = f"Monotonic clock drift within tolerance: {drift:.0f}ms"
            anchor["last_server_mono_seen"] = server_mono_now
            # ─── SAFE MUTATION: ONLY UPDATE ON SUCCESS ───
            await MonotonicService.update_anchor(roll_number, anchor)

        return result
