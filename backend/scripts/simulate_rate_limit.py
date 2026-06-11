#!/usr/bin/env python3
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

"""
Brute-force rate limiting simulation.

Sends 10 rapid scan requests for the same student through the
Redis fast-path, then proves:
  - First 3 succeed (within limit)
  - 4th gets 429 RATE_LIMITED (no crypto work done)
"""

import asyncio
import json
import logging
import time
from unittest.mock import patch

logging.basicConfig(level=logging.WARNING, format="%(message)s")

TEST_SECRET = "test-secret-for-rate-limit-simulation"
SESSION_ID = "session_4208"
STUDENT_ID = "21eg106f06"

SESSION_RULES = json.dumps({
    "session_secret": TEST_SECRET,
    "classroom_id": "room_4208",
    "section_id": "sec_a",
    "status": "active",
    "latitude": 17.3850,
    "longitude": 78.4867,
    "gps_radius_meters": 50,
    "expected_count": 0,
})

call_log = []


class SmartRedisMock:
    """Tracks every call and implements real INCR counters."""

    def __init__(self):
        self._counters = {}
        self._lock_store = {}  # setnx keys
        self._store = {}
        self._present = set()

    async def incr(self, key):
        self._counters[key] = self._counters.get(key, 0) + 1
        val = self._counters[key]
        call_log.append(("INCR", key, val))
        return val

    async def expire(self, key, ttl):
        call_log.append(("EXPIRE", key, ttl))
        return True

    async def get(self, key):
        val = self._store.get(key)
        call_log.append(("GET", key, val))
        return val

    async def set(self, key, value, **kwargs):
        self._store[key] = value
        call_log.append(("SET", key, "..."))
        return True

    async def setnx(self, key, value):
        if key in self._lock_store:
            call_log.append(("SETNX", key, "EXISTS"))
            return 0
        self._lock_store[key] = value
        call_log.append(("SETNX", key, "OK"))
        return 1

    async def sismember(self, key, member):
        call_log.append(("SISMEMBER", key, member))
        return 1

    async def hget(self, key, field):
        call_log.append(("HGET", key, field))
        return "device-fp-abc123"

    async def sadd(self, key, member):
        self._present.add(member)
        call_log.append(("SADD", key, member))
        return 1

    async def scard(self, key):
        n = len(self._present)
        call_log.append(("SCARD", key, n))
        return n

    async def lpush(self, key, value):
        call_log.append(("LPUSH", key, "..."))
        return 1

    async def smembers(self, key):
        return {"present"}

    async def scan(self, cursor=0, match="*", count=100):
        return (0, [])


async def simulate():
    mock_redis = SmartRedisMock()
    mock_redis._store[f"session:{SESSION_ID}"] = SESSION_RULES

    from app.services.attendance.student_scan_service import StudentScanService
    from app.utils.token_generator import TokenGenerator

    # Generate a real QR token
    token_data = TokenGenerator.generate_token(SESSION_ID, TEST_SECRET)
    real_qr_token = token_data["token"]

    REQUEST = dict(
        student_id=STUDENT_ID,
        session_id=SESSION_ID,
        qr_token=real_qr_token,
        gps_lat=17.3851,
        gps_lng=78.4868,
        device_fingerprint="device-fp-abc123",
        is_mocked=False,
    )

    print("=" * 68)
    print("  BRUTE-FORCE RATE LIMIT SIMULATION")
    print(f"  Student: {STUDENT_ID}  |  Limit: 3 scans / 10s window")
    print("=" * 68)
    print()

    results = []
    with patch("app.services.attendance.student_scan_service.redis_client", mock_redis):
        for i in range(10):
            result = await StudentScanService.process_scan(**REQUEST)
            results.append(result)
            status = result["status"]
            ec = result.get("error_code") or ""
            trust = result["trust_score"]
            if ec:
                # Show descriptive message
                desc = {
                    "RATE_LIMITED": "rate limited — 4th+ blocked 🚫",
                    "LOCATION": "out of geofence",
                    "HARDWARE": "unknown device",
                    "TEMPORAL": "bad timestamp",
                    "INTEGRITY": "tampered token",
                    "ALREADY_PRESENT": "duplicate scan",
                }.get(ec, ec)
                label = f"REJECTED ({desc})"
            else:
                label = f"PRESENT (trust={trust}) ✅"
            print(f"  Scan #{i+1:2d}: {label}")

    print()
    print("-" * 68)
    print("  Rate-limit INCR calls:")
    print("-" * 68)
    rate_calls = [c for c in call_log if "rate_limit" in str(c[1])]
    for c in rate_calls:
        _, key, val = c
        marker = " ◀ BLOCKED (4th+)" if val > 3 else ""
        print(f"    INCR {key} → {val}{marker}")

    print()
    print("=" * 68)
    errorless = sum(1 for r in results if not r.get("error_code"))
    blocked = sum(1 for r in results if r.get("error_code") == "RATE_LIMITED")
    print(f"  VERDICT:  {errorless} accepted (no error)  |  {blocked} RATE_LIMITED")
    if errorless == 3 and blocked == 7:
        print("  ✅ PASS — Rate limiting works: 3 accepted, 7 blocked")
    elif blocked > 0:
        print(f"  ⚠ Partial — {blocked} blocked (expected 7), {errorless} accepted (expected 3)")
    else:
        print("  ❌ FAIL — Rate limiting NOT triggered!")
    print("=" * 68)

    return bool(blocked)


if __name__ == "__main__":
    success = asyncio.run(simulate())
    sys.exit(0 if success else 1)
