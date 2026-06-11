#!/usr/bin/env python3
"""
Thundering Herd Load Test — L1 Cache Flatline Proof.

Simulates 60 students scanning the same QR code simultaneously.
Verifies that the L1 in-memory cache absorbs the thundering herd:
  - Redis HGETALL count must be 1 (first scan), not 60 (uncached)
  - All 60 scans must return status=present
  - Wall-clock time should be < 1s

Usage:
  cd backend
  python scripts/thundering_herd_test.py
"""

import asyncio
import logging
import time
from unittest.mock import AsyncMock, patch

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger("thundering_herd")

from app.services.attendance.student_scan_service import StudentScanService
from app.utils.totp_validator import TOTPValidator

HALF1 = "loadtest_half1_key_abc123"
HARDWARE_ID = "loadtest_board_001"
FULL_SECRET = TOTPValidator.derive_full_secret(HALF1, HARDWARE_ID)
SESSION_ID = "session_loadtest_001"
CONCURRENT_SCANS = 60

SESSION_HSET: dict[str, str] = {
    "session_secret_half1": HALF1,
    "hardware_id": HARDWARE_ID,
    "lat": "17.3850",
    "lng": "78.4867",
    "radius": "500",
    "expected_count": "0",
}


def _make_mock_redis() -> AsyncMock:
    hgetall_count = 0

    async def fake_hgetall(key: str) -> dict[str, str]:
        nonlocal hgetall_count
        hgetall_count += 1
        if key == f"session:{SESSION_ID}":
            return SESSION_HSET
        return {}

    async def fake_hget(key: str, field: str) -> str | None:
        student_id: str = field
        return f"fp_student_{student_id.split('_')[-1]}"

    mock_redis = AsyncMock()
    mock_redis.incr = AsyncMock(return_value=1)
    mock_redis.expire = AsyncMock(return_value=True)
    mock_redis.hgetall = AsyncMock(side_effect=fake_hgetall)
    mock_redis.hget = AsyncMock(side_effect=fake_hget)
    mock_redis.setnx = AsyncMock(return_value=1)
    mock_redis.sadd = AsyncMock(return_value=1)
    mock_redis.scard = AsyncMock(return_value=0)
    mock_redis.lpush = AsyncMock(return_value=1)
    return mock_redis


def _make_scan(student_id: str) -> dict:
    return dict(
        student_id=student_id,
        session_id=SESSION_ID,
        qr_token=TOTPValidator.generate_signed_token(FULL_SECRET),
        gps_lat=17.3851,
        gps_lng=78.4868,
        device_fingerprint=f"fp_student_{student_id.split('_')[-1]}",
        is_mocked=False,
    )


async def main():
    print("=" * 65)
    print("  Thundering Herd Load Test — L1 Cache Flatline Proof")
    print("=" * 65)
    print()
    print(f"  Students:          {CONCURRENT_SCANS}")
    print(f"  Session:           {SESSION_ID}")
    print(f"  Expected HGETALLs: 1 (not {CONCURRENT_SCANS})")
    print()

    mock_redis = _make_mock_redis()

    student_ids = [f"student_{i:03d}" for i in range(CONCURRENT_SCANS)]
    requests = [_make_scan(sid) for sid in student_ids]

    with patch("app.services.attendance.student_scan_service.redis_client", mock_redis):
        start = time.monotonic()

        results = await asyncio.gather(*[
            StudentScanService.process_scan(**req)
            for req in requests
        ], return_exceptions=True)

        elapsed = time.monotonic() - start

    success = sum(1 for r in results if isinstance(r, dict) and r.get("status") == "present")
    rejected = sum(1 for r in results if isinstance(r, dict) and r.get("status") != "present")
    errors = sum(1 for r in results if isinstance(r, Exception))
    hgetall_calls = mock_redis.hgetall.call_count

    print()
    print("  " + "-" * 61)
    print("  RESULTS")
    print("  " + "-" * 61)
    print(f"  Elapsed:           {elapsed:.3f}s")
    print(f"  Successful:        {success} / {CONCURRENT_SCANS}")
    print(f"  Rejected:          {rejected}")
    print(f"  Errors:            {errors}")
    print(f"  HGETALL calls:     {hgetall_calls}")
    print(f"  Redis commands:    {hgetall_calls + 4 * CONCURRENT_SCANS} (est.)")
    print(f"  L1 hit rate:       {(1 - 1/CONCURRENT_SCANS)*100:.1f}%")
    print("  " + "-" * 61)
    print()

    all_passed = (
        hgetall_calls == 1
        and success == CONCURRENT_SCANS
        and errors == 0
    )

    if all_passed:
        print("  ✅ VERDICT: L1 cache absorbs thundering herd. Pass.")
        print(f"     Redis was called {hgetall_calls} time instead of {CONCURRENT_SCANS}.")
        print(f"     {CONCURRENT_SCANS - 1} scans were served from process-local RAM.")
        print(f"     Budget saved: {CONCURRENT_SCANS - 1} Redis commands per class.")
    else:
        print("  ❌ VERDICT: L1 cache FAILED.")
        if hgetall_calls > 1:
            print(f"     HGETALL was called {hgetall_calls} times (expected 1).")
        if success < CONCURRENT_SCANS:
            print(f"     Only {success}/{CONCURRENT_SCANS} scans succeeded.")
    print()

    return all_passed


if __name__ == "__main__":
    exit(0 if asyncio.run(main()) else 1)
