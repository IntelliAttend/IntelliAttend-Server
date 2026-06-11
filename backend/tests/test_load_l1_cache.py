"""
Load test: 60 concurrent scans, prove L1 cache absorbs thundering herd.

Measures:
  - Redis HGETALL count: must be 1 (first scan), not 60 (uncached)
  - Wall-clock time: 60 concurrent requests to verify no regression
  - All scans return status=present

Usage:
  pytest tests/test_load_l1_cache.py -v --log-cli-level=INFO
"""

import asyncio
import logging
import time
from unittest.mock import AsyncMock, patch

import pytest

from app.services.attendance.student_scan_service import StudentScanService
from app.utils.totp_validator import TOTPValidator

logger = logging.getLogger(__name__)

HALF1 = "loadtest_half1_key_abc123"
HARDWARE_ID = "loadtest_board_001"
FULL_SECRET = TOTPValidator.derive_full_secret(HALF1, HARDWARE_ID)
SESSION_ID = "session_loadtest_001"
DEVICE_FP_PREFIX = "fp_student_"

SESSION_HSET: dict[str, str] = {
    "session_secret_half1": HALF1,
    "hardware_id": HARDWARE_ID,
    "lat": "17.3850",
    "lng": "78.4867",
    "radius": "500",
    "expected_count": "0",
}

CONCURRENT_SCANS = 60


def _make_mock_redis() -> AsyncMock:
    """Build a mock Redis with a detectable HGETALL call counter.

    The hgetall side effect is a real async function that:
      1. Increments a counter on every call
      2. Returns the session HSET
    Verification: after 60 concurrent scans, counter == 1 (L1 cached the rest).
    """
    hgetall_count = 0

    async def fake_incr(key: str) -> int:
        if "rate_limit" in key:
            return 1
        return 1

    async def fake_hgetall(key: str) -> dict[str, str]:
        nonlocal hgetall_count
        hgetall_count += 1
        logger.info(
            "HGETALL #%d for key=%s",
            hgetall_count, key,
        )
        if key == f"session:{SESSION_ID}":
            return SESSION_HSET
        return {}

    async def fake_hget(key: str, field: str) -> str | None:
        student_id: str = field
        return f"{DEVICE_FP_PREFIX}{student_id.split('_')[-1]}"

    mock_redis = AsyncMock()
    mock_redis.incr = AsyncMock(side_effect=fake_incr)
    mock_redis.expire = AsyncMock(return_value=True)
    mock_redis.hgetall = AsyncMock(side_effect=fake_hgetall)
    mock_redis.hget = AsyncMock(side_effect=fake_hget)
    mock_redis.setnx = AsyncMock(return_value=1)
    mock_redis.sadd = AsyncMock(return_value=1)
    mock_redis.scard = AsyncMock(return_value=0)
    mock_redis.lpush = AsyncMock(return_value=1)
    mock_redis.get = AsyncMock(return_value=None)
    mock_redis.setex = AsyncMock(return_value=True)
    mock_redis.smembers = AsyncMock(return_value=[])

    return mock_redis


def _scan_for_student(student_id: str) -> dict:
    """Build a scan request for a given student (unique QR token per call)."""
    return {
        "student_id": student_id,
        "session_id": SESSION_ID,
        "qr_token": TOTPValidator.generate_signed_token(FULL_SECRET),
        "gps_lat": 17.3851,
        "gps_lng": 78.4868,
        "device_fingerprint": f"{DEVICE_FP_PREFIX}{student_id.split('_')[-1]}",
        "is_mocked": False,
    }


@pytest.mark.asyncio
class TestL1CacheThunderingHerd:

    async def test_60_concurrent_scans_produce_1_hgetall(self):
        """60 students scanning simultaneously → L1 cache serves 59, Redis serves 1.

        This proves the L1 Micro-TTL cache absorbs the thundering herd.
        If this test fails (hgetall_count > 1), the L1 cache is broken.
        """
        mock_redis = _make_mock_redis()

        student_ids = [f"student_{i:03d}" for i in range(CONCURRENT_SCANS)]
        requests = [_scan_for_student(sid) for sid in student_ids]

        with patch("app.core.redis.redis_client", mock_redis):
            start = time.monotonic()

            results = await asyncio.gather(*[
                StudentScanService.process_scan(**req)
                for req in requests
            ], return_exceptions=True)

            elapsed = time.monotonic() - start

        success_count = 0
        reject_count = 0
        for r in results:
            if isinstance(r, Exception):
                logger.error("Scan raised exception: %s", r)
                reject_count += 1
            elif r.get("status") == "present":
                success_count += 1
            else:
                logger.warning("Scan rejected: %s", r)
                reject_count += 1

        hgetall_calls = mock_redis.hgetall.call_count

        logger.info("=" * 60)
        logger.info("LOAD TEST RESULTS (60 concurrent scans)")
        logger.info("  Elapsed:          %.3fs", elapsed)
        logger.info("  Successful:       %d / %d", success_count, CONCURRENT_SCANS)
        logger.info("  Rejected:         %d", reject_count)
        logger.info("  HGETALL calls:    %d", hgetall_calls)
        logger.info("  Redis commands:   %d (est.)", hgetall_calls + 4 * CONCURRENT_SCANS)
        logger.info("  L1 hit rate:      %.1f%%", (1 - 1 / CONCURRENT_SCANS) * 100 if hgetall_calls == 1 else 0)
        logger.info("=" * 60)

        assert hgetall_calls == 1, (
            f"L1 cache FAILED: HGETALL was called {hgetall_calls} times "
            f"(expected 1 — first scan only; remaining {CONCURRENT_SCANS - 1} should hit L1)"
        )
        assert success_count == CONCURRENT_SCANS, (
            f"Only {success_count}/{CONCURRENT_SCANS} scans succeeded "
            f"({reject_count} rejected)"
        )
        assert elapsed < 5.0, (
            f"60 concurrent scans took {elapsed:.2f}s — possible performance regression"
        )

    async def test_l1_cache_eviction_and_reload(self):
        """After explicit L1 clear, second scan does a fresh HGETALL."""
        from app.core.session_cache import clear_all
        clear_all()
        mock_redis = _make_mock_redis()

        with patch("app.core.redis.redis_client", mock_redis):
            result1 = await StudentScanService.process_scan(
                **_scan_for_student("student_101")
            )
            assert result1["status"] == "present"

            clear_all()

            result2 = await StudentScanService.process_scan(
                **_scan_for_student("student_102")
            )
            assert result2["status"] == "present"

        hgetall_calls = mock_redis.hgetall.call_count

        logger.info("L1 eviction test: 2 scans with clear → %d HGETALLs", hgetall_calls)

        assert hgetall_calls == 2, (
            f"Expected 2 HGETALLs after L1 clear, got {hgetall_calls} "
            f"(L1 cache was not evicted)"
        )
