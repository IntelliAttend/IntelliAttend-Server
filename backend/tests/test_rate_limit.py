"""
Unit tests for rate limiting on the v2 scan fast-path.

Covers:
  - 3 scans allowed per 10s window per student
  - 4th scan returns RATE_LIMITED error code
  - Rate limit fires after Gate 1 (crypto) but before Gate 2 (device binding)
  - Signed timestamp payload format
  - Legacy epoch-windowed backward compatibility
"""

import json
import time
from unittest.mock import AsyncMock, patch

import pytest

from app.services.attendance.student_scan_service import StudentScanService
import app.services.attendance.student_scan_service
app.services.attendance.student_scan_service.RATE_LIMIT_MAX_SCANS = 3
from app.utils.totp_validator import TOTPValidator

HALF1 = "testhalf1key"
HARDWARE_ID = "testboard001"

# Derive full_secret the same way the server does from the split-knowledge halves
FULL_SECRET = TOTPValidator.derive_full_secret(HALF1, HARDWARE_ID)

SESSION_ID = "session_001"
STUDENT_ID = "student_001"
DEVICE_FP = "fp_001"

# Redis with decode_responses=True returns str keys/values.
SESSION_RULES: dict[str, str] = {
    "session_secret_half1": HALF1,
    "hardware_id": HARDWARE_ID,
    "lat": "17.3850",
    "lng": "78.4867",
    "radius": "500",
    "expected_count": "0",
}


def _make_request(**overrides: str) -> dict:
    """Build a request dict with a freshly-generated (non-expired) QR token."""
    payload = dict(
        student_id=STUDENT_ID,
        session_id=SESSION_ID,
        qr_token=TOTPValidator.generate_signed_token(FULL_SECRET),
        gps_lat=17.3851,
        gps_lng=78.4868,
        device_fingerprint=DEVICE_FP,
        is_mocked=False,
    )
    payload.update(overrides)
    return payload


def _make_mock_redis() -> AsyncMock:
    """Build a mock Redis that serves session rules and passes all checks."""
    counters: dict[str, int] = {}

    async def fake_incr(key: str) -> int:
        counters[key] = counters.get(key, 0) + 1
        return counters[key]

    async def fake_hgetall(key: str) -> dict[str, str]:
        if key == f"session:{SESSION_ID}":
            return SESSION_RULES
        return {}

    mock_redis = AsyncMock()
    mock_redis.incr = AsyncMock(side_effect=fake_incr)
    mock_redis.expire = AsyncMock(return_value=True)
    mock_redis.hgetall = AsyncMock(side_effect=fake_hgetall)
    mock_redis.setnx = AsyncMock(return_value=1)
    mock_redis.sadd = AsyncMock(return_value=1)
    mock_redis.scard = AsyncMock(return_value=1)
    mock_redis.lpush = AsyncMock(return_value=1)
    mock_redis.hget = AsyncMock(return_value=DEVICE_FP)
    mock_redis.get = AsyncMock(return_value=None)
    mock_redis.setex = AsyncMock(return_value=True)
    mock_redis.smembers = AsyncMock(return_value=[])
    return mock_redis


@pytest.mark.asyncio
class TestRateLimit:

    @pytest.fixture(autouse=True)
    def clean_l1_cache(self):
        from app.core.session_cache import clear_all
        clear_all()

    async def test_first_three_accepted_fourth_rate_limited(self):
        """Scans 1-3 pass, scan 4 returns RATE_LIMITED."""
        mock_redis = _make_mock_redis()

        with patch("app.core.redis.redis_client", mock_redis):
            for i in range(1, 4):
                result = await StudentScanService.process_scan(**_make_request())
                assert result["status"] == "present", f"Scan {i} should be accepted"
                assert result.get("error_code") is None, f"Scan {i} should have no error"

            result = await StudentScanService.process_scan(**_make_request())
            assert result.get("error_code") == "RATE_LIMITED", "4th scan should be rate limited"

    async def test_different_students_independent_counters(self):
        """Two students can each get 3 scans without interfering."""
        mock_redis = _make_mock_redis()

        with patch("app.core.redis.redis_client", mock_redis):
            for i in range(3):
                r = await StudentScanService.process_scan(**_make_request())
                assert r.get("error_code") is None

            for i in range(3):
                r = await StudentScanService.process_scan(
                    **(_make_request(student_id="student_002"))
                )
                assert r.get("error_code") is None

            r = await StudentScanService.process_scan(**_make_request())
            assert r.get("error_code") == "RATE_LIMITED"

            r = await StudentScanService.process_scan(
                **(_make_request(student_id="student_002"))
            )
            assert r.get("error_code") == "RATE_LIMITED"

    async def test_rate_limit_after_crypto_before_device_binding(self):
        """Rate limit fires after Gate 1 (crypto) but before Gate 2 (device binding).

        Gate 1 (GET session + CPU crypto) must succeed.
        Gate 2 (HGET device) must NOT be called — rate limit blocks it.
        """
        counters: dict[str, int] = {"rate_limit:scan:student_001": 3}

        async def fake_incr(key: str) -> int:
            counters[key] = counters.get(key, 0) + 1
            return counters[key]

        mock_redis = AsyncMock()
        mock_redis.incr = AsyncMock(side_effect=fake_incr)
        mock_redis.expire = AsyncMock(return_value=True)

        async def fake_hgetall(key: str) -> dict[str, str]:
            if key == f"session:{SESSION_ID}":
                return SESSION_RULES
            return {}

        mock_redis.hgetall = AsyncMock(side_effect=fake_hgetall)

        mock_redis.hget = AsyncMock(side_effect=AssertionError("hget called after rate limit — Gate 2 should not run"))
        mock_redis.sadd = AsyncMock(side_effect=AssertionError("sadd called after rate limit"))
        mock_redis.setnx = AsyncMock(side_effect=AssertionError("setnx called after rate limit"))

        with patch("app.core.redis.redis_client", mock_redis):
            result = await StudentScanService.process_scan(**_make_request())
            assert result.get("error_code") == "RATE_LIMITED"

        mock_redis.hgetall.assert_called_once_with(f"session:{SESSION_ID}")
        mock_redis.hget.assert_not_called()
        mock_redis.sadd.assert_not_called()

    async def test_legacy_epoch_token_backward_compat(self):
        """Legacy epoch-windowed tokens still validate (backward compat during migration)."""
        legacy_token = TOTPValidator.generate_token(FULL_SECRET, int(time.time() * 1000))
        mock_redis = _make_mock_redis()

        with patch("app.core.redis.redis_client", mock_redis):
            result = await StudentScanService.process_scan(
                **(_make_request(qr_token=legacy_token))
            )
            assert result["status"] == "present"

    async def test_expired_signed_token_rejected(self):
        """A signed token with age > 15s should be rejected at Gate 1."""
        old_timestamp = int(time.time()) - 20
        expired_token = TOTPValidator.generate_signed_token(FULL_SECRET, old_timestamp)
        mock_redis = _make_mock_redis()

        with patch("app.core.redis.redis_client", mock_redis):
            result = await StudentScanService.process_scan(
                **(_make_request(qr_token=expired_token))
            )
            assert result.get("error_code") == "QR_EXPIRED"
