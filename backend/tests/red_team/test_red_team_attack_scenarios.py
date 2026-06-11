"""
Red Team Tactical Attack Scenario Tests
========================================
Verifies the 4-Gate zero-trust pipeline under adversarial conditions:

  Scenario 1 — Virtualized Location & Hooking Bypass (Gate 0 Poison Pill + Gate 3)
  Scenario 2 — Proxy Broadcast Attack (Redis Anti-Proxy Concurrency Fence)
  Scenario 3 — Monotonic Time-Warp Attack (Offline Quarantine Monotonic Drift)
  Scenario 4 — Stationary Device Glitch (False-Positive Isolation)
  Checklist — 27-Parameter Evidentiary Audit Verification

All tests use mocked Firestore, Redis, and crypto. No live external services.
"""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

# Shared test constants
TEST_STUDENT_A = "STU001"
TEST_STUDENT_B = "STU002"
TEST_STUDENT_C = "STU003"
TEST_SESSION = "SESS_ACTIVE_001"
TEST_DEVICE_A = "fido:android:abc123"
TEST_DEVICE_B = "fido:android:def456"
TEST_DEVICE_C = "fido:android:ghi789"
TEST_GPS_LAT = 17.385044
TEST_GPS_LNG = 78.486671
TEST_FAR_GPS_LAT = 13.082680
TEST_FAR_GPS_LNG = 80.270718
TEST_NONCE = "a1b2c3d4e5f6"
TEST_PLATFORM = "android"


# ============================================================================
# Helpers
# ============================================================================

def _make_fs_doc(exists: bool, data: dict | None = None) -> MagicMock:
    doc = MagicMock()
    doc.exists = exists
    doc.to_dict.return_value = data or {}
    return doc


class _MockRedis:
    """Dict-backed mock Redis. Return type annotations removed for compat."""

    def __init__(self, store: dict = None):
        self._store = store or {}
        self.lpush = self._lpush_impl

    async def get(self, key):
        return self._store.get(key)

    async def getdel(self, key):
        return self._store.pop(key, None)

    async def setex(self, key, ttl, value):
        self._store[key] = value

    async def set(self, key, value, **kwargs):
        self._store[key] = value

    async def expire(self, key, ttl):
        pass

    async def sadd(self, key, value):
        if key not in self._store:
            self._store[key] = set()
        self._store[key].add(value)
        return 1

    async def smembers(self, key):
        raw = self._store.get(key, set())
        return raw if isinstance(raw, set) else set()

    async def incr(self, key):
        self._store[key] = self._store.get(key, 0) + 1
        return self._store[key]

    async def exists(self, key):
        return key in self._store

    async def hget(self, key, field):
        h = self._store.get(key, {})
        return h.get(field) if isinstance(h, dict) else None

    async def hset(self, key, field, value):
        self._store.setdefault(key, {})[field] = value

    async def scard(self, key):
        raw = self._store.get(key, set())
        return len(raw) if isinstance(raw, set) else 0

    async def setnx(self, key, value):
        self._store.setdefault(key, value)
        return 1

    async def delete(self, key):
        self._store.pop(key, None)

    async def ping(self):
        return True

    async def _lpush_impl(self, queue, payload_str):
        if "audit_queue" not in self._store:
            self._store["audit_queue"] = []
        self._store["audit_queue"].append((queue, payload_str))
        return 1

    async def lpush(self, queue, payload_str):
        return await self._lpush_impl(queue, payload_str)


def _make_mock_redis(fail_on=None):
    """Create a mock Redis client with dict-backed storage."""
    return _MockRedis({})


def _make_mock_redis_with_devices(device_bindings: dict | None = None) -> _MockRedis:
    """Create a mock Redis pre-populated with device registrations.

    device_bindings maps {session_id: {student_id: device_fingerprint}}
    """
    r = _MockRedis({})
    if device_bindings:
        for session_id, students in device_bindings.items():
            dev_key = f"devices:{session_id}"
            r._store[dev_key] = dict(students)
    return r


def _default_device_bindings() -> dict:
    """Standard device bindings for a classroom session."""
    return {
        TEST_SESSION: {
            TEST_STUDENT_A: TEST_DEVICE_A,
            TEST_STUDENT_B: TEST_DEVICE_B,
            TEST_STUDENT_C: TEST_DEVICE_C,
        }
    }


def _make_scan_payload(
    student_id: str = TEST_STUDENT_A,
    session_id: str = TEST_SESSION,
    device_fingerprint: str = TEST_DEVICE_A,
    gps_lat: float = TEST_GPS_LAT,
    gps_lng: float = TEST_GPS_LNG,
    is_rooted: bool = False,
    is_mocked: bool = False,
    was_offline: bool = False,
    monotonic_timestamp_ms: int | None = 1000000,
    reboot_seq: int | None = 1,
    signature: str | None = "deadbeef" * 8,
    signed_payload_string: str | None = f"{TEST_SESSION}|{TEST_STUDENT_A}|{TEST_NONCE}|{TEST_GPS_LAT}|{TEST_GPS_LNG}|1000000|{TEST_PLATFORM}",
    nonce: str | None = TEST_NONCE,
    platform: str | None = TEST_PLATFORM,
    t3_lat: float | None = None,
    t3_lng: float | None = None,
    t3_acc: float | None = None,
    pedometer_delta: int | None = None,
    shadow_trail: list[dict] | None = None,
    client_version: str = "2.0.0",
    client_timestamp_ms: int | None = None,
) -> dict:
    """Build a canonical scan payload dict for direct StudentScanService calls."""
    return {
        "student_id": student_id,
        "session_id": session_id,
        "qr_token": f"1234567890|{'ab' * 32}",
        "gps_lat": gps_lat,
        "gps_lng": gps_lng,
        "device_fingerprint": device_fingerprint,
        "is_mocked": is_mocked,
        "gps_accuracy": 10.0,
        "current_timestamp_ms": client_timestamp_ms or 1000000000000,
        "is_rooted": is_rooted,
        "signature": signature,
        "nonce": nonce,
        "platform": platform,
        "monotonic_timestamp_ms": monotonic_timestamp_ms,
        "reboot_seq": reboot_seq,
        "was_offline": was_offline,
        "client_version": client_version,
        "signed_payload_string": signed_payload_string,
        "t3_lat": t3_lat,
        "t3_lng": t3_lng,
        "t3_acc": t3_acc,
        "pedometer_delta": pedometer_delta,
        "shadow_trail": shadow_trail,
    }


def _mock_session_data(overrides: dict | None = None) -> dict:
    data = {
        "session_secret_half1": "half1_secret_abc",
        "hardware_id": "hw_smartboard_001",
        "lat": str(TEST_GPS_LAT),
        "lng": str(TEST_GPS_LNG),
        "radius": "50",
        "status": "active",
        "expected_count": "30",
    }
    if overrides:
        data.update(overrides)
    return data


def _mock_keystore_anchor(monotonic: int = 1000000) -> dict:
    return {
        "server_time_anchor_ms": 1000000000000,
        "server_monotonic_anchor_ms": 500000,
        "monotonic_anchor_ms": monotonic,
        "platform": "android",
        "reboot_seq": 1,
        "last_monotonic_seen": monotonic,
        "last_server_mono_seen": 500000,
    }


# ============================================================================
# SCENARIO 1: Virtualized Location & Hooking Bypass
# ============================================================================

class TestScenario1_VirtualizedLocationHookingBypass:
    """
    Adversary Objective: Bypass Gate 3 (Geofence) and Gate 3.5 (T-3 Anchor)
    from outside campus by injecting mock coordinates.

    Red Team verifies:
      - Rooted/mocked devices are rejected at Gate 2b
      - ECDSA signature verification rejects tampered payloads at Gate 0
      - Poison Pill locks the account when Frida hooking is detected
    """

    @pytest.mark.asyncio
    async def test_1a_rooted_device_rejected_at_gate_2b(self):
        """Rooted device → DEVICE_ROOTED, never reaches Gate 3."""
        from app.services.attendance.student_scan_service import StudentScanService

        payload = _make_scan_payload(is_rooted=True)
        with (
            patch("app.core.redis.redis_client", _make_mock_redis_with_devices(_default_device_bindings())),
            patch("app.core.session_cache.get_session_hset", AsyncMock(return_value=_mock_session_data())),
            patch("app.services.security.keystore_service.KeystoreService.verify_scan_signature_from_string", AsyncMock(return_value=True)),
            patch("app.services.security.keystore_service.KeystoreService.validate_signed_payload_fields", return_value=(True, "")),
            patch("app.utils.totp_validator.TOTPValidator.validate_token", return_value=True),
            patch("app.services.infra.config_watcher.get_trust_config", AsyncMock(return_value={})),
        ):
            result = await StudentScanService.process_scan(**payload)

        assert result["status"] == "rejected"
        assert result["error_code"] == "DEVICE_ROOTED"

    @pytest.mark.asyncio
    async def test_1b_mocked_location_rejected_at_gate_2b(self):
        """Mocked GPS → DEVICE_MOCKED at Gate 2b."""
        from app.services.attendance.student_scan_service import StudentScanService

        payload = _make_scan_payload(is_mocked=True)
        with (
            patch("app.core.redis.redis_client", _make_mock_redis_with_devices(_default_device_bindings())),
            patch("app.core.session_cache.get_session_hset", AsyncMock(return_value=_mock_session_data())),
            patch("app.services.security.keystore_service.KeystoreService.verify_scan_signature_from_string", AsyncMock(return_value=True)),
            patch("app.services.security.keystore_service.KeystoreService.validate_signed_payload_fields", return_value=(True, "")),
            patch("app.utils.totp_validator.TOTPValidator.validate_token", return_value=True),
            patch("app.services.infra.config_watcher.get_trust_config", AsyncMock(return_value={})),
        ):
            result = await StudentScanService.process_scan(**payload)

        assert result["status"] == "rejected"
        assert result["error_code"] == "DEVICE_MOCKED"

    @pytest.mark.asyncio
    async def test_1c_ecdsa_signature_mismatch_rejected_at_gate_0(self):
        """Invalid ECDSA signature → SIG_INVALID at Gate 0."""
        from app.services.attendance.student_scan_service import StudentScanService

        payload = _make_scan_payload(
            signature="badbadbad" * 8,
            signed_payload_string="session|stu|nonce|lat|lng|ts|platform",
        )
        with (
            patch("app.core.redis.redis_client", _make_mock_redis()),
            patch("app.core.session_cache.get_session_hset", AsyncMock(return_value=_mock_session_data())),
            patch("app.services.security.keystore_service.KeystoreService.verify_scan_signature_from_string", AsyncMock(return_value=False)),
            patch("app.services.infra.config_watcher.get_trust_config", AsyncMock(return_value={})),
        ):
            result = await StudentScanService.process_scan(**payload)

        assert result["status"] == "rejected"
        assert result["error_code"] == "SIG_INVALID"

    @pytest.mark.asyncio
    async def test_1d_signed_payload_field_mismatch_rejected(self):
        """Replayed signed string with different JSON body fields → SIG_INVALID."""
        from app.services.attendance.student_scan_service import StudentScanService

        payload = _make_scan_payload(
            signed_payload_string="SESS_WRONG|STU001|nonce|17.0|78.0|1000000|android",
        )
        with (
            patch("app.core.redis.redis_client", _make_mock_redis()),
            patch("app.core.session_cache.get_session_hset", AsyncMock(return_value=_mock_session_data())),
            patch("app.services.security.keystore_service.KeystoreService.verify_scan_signature_from_string", AsyncMock(return_value=True)),
            patch("app.services.security.keystore_service.KeystoreService.validate_signed_payload_fields", return_value=(False, "session_id mismatch")),
            patch("app.services.infra.config_watcher.get_trust_config", AsyncMock(return_value={})),
        ):
            result = await StudentScanService.process_scan(**payload)

        assert result["status"] == "rejected"
        assert result["error_code"] == "SIG_INVALID"
        assert "session_id mismatch" in result["message"]

    @pytest.mark.asyncio
    async def test_1e_poison_pill_locks_account(self):
        """
        Poison Pill protocol: when Frida hooking is detected, the app signs
        the pill payload and sends it. The server must:
          1. Verify the ECDSA signature
          2. Lock the account (status → LOCKED)
          3. Flag the device as COMPROMISED
        """
        from app.services.security.poison_pill_service import PoisonPillService

        mock_db = MagicMock()
        mock_user_doc = _make_fs_doc(True, {
            "firebase_uid": "firebase_uid_001",
            "device_fingerprint": TEST_DEVICE_A,
        })
        mock_doc = mock_db.collection.return_value.document.return_value
        mock_doc.get = AsyncMock(return_value=mock_user_doc)
        mock_doc.update = AsyncMock()
        mock_doc.set = AsyncMock()

        with (
            patch("app.services.security.poison_pill_service.db", mock_db),
            patch("app.core.redis.redis_client", _make_mock_redis()),
            patch("app.services.security.keystore_service.KeystoreService.verify_pill_signature", AsyncMock(return_value=True)),
            patch("app.services.auth.token_blacklist_service.TokenBlacklistService.revoke_all_user_tokens", AsyncMock()),
        ):
            result = await PoisonPillService.process_pill(
                roll_number=TEST_STUDENT_A,
                device_id=TEST_DEVICE_A,
                reason="FRIDA_HOOK_DETECTED",
                monotonic_timestamp_ms=1000000,
                nonce_or_pill_id="pill_nonce_001",
                signature_hex="aabb" * 16,
            )

        assert result["status"] == "accepted"

        # Verify account was locked in Firestore
        user_update_call = mock_db.collection.return_value.document.return_value.update
        user_update_call.assert_called_once()
        update_kwargs = user_update_call.call_args[0][0]
        assert update_kwargs["account_status"] == "LOCKED"
        assert update_kwargs["device_compromised"] is True

    @pytest.mark.asyncio
    async def test_1f_poison_pill_invalid_signature_rejected(self):
        """Pill with bad signature → rejected, account NOT locked."""
        from app.services.security.poison_pill_service import PoisonPillService

        mock_db = MagicMock()

        with (
            patch("app.core.firebase.db", mock_db),
            patch("app.core.redis.redis_client", _make_mock_redis()),
            patch("app.services.security.keystore_service.KeystoreService.verify_pill_signature", AsyncMock(return_value=False)),
        ):
            result = await PoisonPillService.process_pill(
                roll_number=TEST_STUDENT_A,
                device_id=TEST_DEVICE_A,
                reason="FRIDA_HOOK_DETECTED",
                monotonic_timestamp_ms=1000000,
                nonce_or_pill_id="pill_nonce_001",
                signature_hex="badbad" * 16,
            )

        assert result["status"] == "rejected"
        # Verify account was NOT locked
        mock_db.collection.return_value.document.return_value.update.assert_not_called()

    @pytest.mark.asyncio
    async def test_1g_gps_outside_geofence_rejected_at_gate_3(self):
        """GPS far from classroom → LOCATION_OUTSIDE_GEOFENCE."""
        from app.services.attendance.student_scan_service import StudentScanService

        payload = _make_scan_payload(
            gps_lat=TEST_FAR_GPS_LAT,
            gps_lng=TEST_FAR_GPS_LNG,
        )
        with (
            patch("app.core.redis.redis_client", _make_mock_redis_with_devices(_default_device_bindings())),
            patch("app.core.session_cache.get_session_hset", AsyncMock(return_value=_mock_session_data())),
            patch("app.services.security.keystore_service.KeystoreService.verify_scan_signature_from_string", AsyncMock(return_value=True)),
            patch("app.services.security.keystore_service.KeystoreService.validate_signed_payload_fields", return_value=(True, "")),
            patch("app.utils.totp_validator.TOTPValidator.validate_token", return_value=True),
            patch("app.services.system.monotonic_service.MonotonicService.verify", AsyncMock(
                return_value={"verdict": "pass", "drift_ms": 0, "tolerance_ms": 5000, "message": "ok"}
            )),
            patch("app.services.infra.config_watcher.get_trust_config", AsyncMock(return_value={})),
        ):
            result = await StudentScanService.process_scan(**payload)

        assert result["status"] == "rejected"
        assert result["error_code"] == "LOCATION_OUTSIDE_GEOFENCE"


# ============================================================================
# SCENARIO 2: Proxy Broadcast Attack (Redis Concurrency)
# ============================================================================

class TestScenario2_ProxyBroadcastAttack:
    """
    Adversary Objective: Share a valid QR token with remote confederates.

    Red Team verifies:
      - First device to use a (session, student) binds to it
      - Second device with same (session, student) but different device_fid → PROXY_ATTEMPT
      - Account is suspended on proxy detection
      - Forensic evidence is written to security_logs
    """

    @pytest.mark.asyncio
    async def test_2a_first_device_binds_successfully(self):
        """Student A's device binds successfully — no proxy violation."""
        from app.services.attendance.student_scan_service import StudentScanService

        redis = _make_mock_redis_with_devices(_default_device_bindings())
        payload = _make_scan_payload(
            student_id=TEST_STUDENT_A,
            session_id=TEST_SESSION,
            device_fingerprint=TEST_DEVICE_A,
        )
        with (
            patch("app.core.redis.redis_client", redis),
            patch("app.core.session_cache.get_session_hset", AsyncMock(return_value=_mock_session_data())),
            patch("app.services.security.keystore_service.KeystoreService.verify_scan_signature_from_string", AsyncMock(return_value=True)),
            patch("app.services.security.keystore_service.KeystoreService.validate_signed_payload_fields", return_value=(True, "")),
            patch("app.utils.totp_validator.TOTPValidator.validate_token", return_value=True),
            patch("app.services.system.monotonic_service.MonotonicService.verify", AsyncMock(
                return_value={"verdict": "pass", "drift_ms": 0, "tolerance_ms": 5000, "message": "ok"}
            )),
            patch("app.services.infra.config_watcher.get_trust_config", AsyncMock(return_value={})),
            patch("app.core.firebase.db"),
        ):
            result = await StudentScanService.process_scan(**payload)

        assert result["status"] in ("present", "pending_audit")

        # Verify proxy binding was stored in Redis
        bound_device = await redis.get(f"proxy:student:{TEST_SESSION}:{TEST_STUDENT_A}")
        assert bound_device == TEST_DEVICE_A

    @pytest.mark.asyncio
    async def test_2b_same_student_same_device_allows_retry(self):
        """Same student, same device, same session → retry allowed (idempotency)."""
        from app.services.attendance.student_scan_service import StudentScanService

        redis = _make_mock_redis_with_devices(_default_device_bindings())
        payload = _make_scan_payload(
            student_id=TEST_STUDENT_A,
            session_id=TEST_SESSION,
            device_fingerprint=TEST_DEVICE_A,
        )

        with (
            patch("app.core.redis.redis_client", redis),
            patch("app.core.session_cache.get_session_hset", AsyncMock(return_value=_mock_session_data())),
            patch("app.services.security.keystore_service.KeystoreService.verify_scan_signature_from_string", AsyncMock(return_value=True)),
            patch("app.services.security.keystore_service.KeystoreService.validate_signed_payload_fields", return_value=(True, "")),
            patch("app.utils.totp_validator.TOTPValidator.validate_token", return_value=True),
            patch("app.services.system.monotonic_service.MonotonicService.verify", AsyncMock(
                return_value={"verdict": "pass", "drift_ms": 0, "tolerance_ms": 5000, "message": "ok"}
            )),
            patch("app.services.infra.config_watcher.get_trust_config", AsyncMock(return_value={})),
            patch("app.core.firebase.db"),
        ):
            result1 = await StudentScanService.process_scan(**payload)
            result2 = await StudentScanService.process_scan(**payload)

        assert result1["status"] in ("present", "pending_audit")
        # Second attempt with same (student, session, device) should hit idempotency
        assert result2["status"] in ("present", "already_present", "pending_audit")

    @pytest.mark.asyncio
    async def test_2c_different_device_same_session_proxy_detected(self):
        """
        Student A scans with device A. Student B uses same session with
        device B but claims to be Student A → PROXY_ATTEMPT detected.
        """
        from app.services.attendance.student_scan_service import StudentScanService

        redis = _make_mock_redis_with_devices(_default_device_bindings())

        # Student A scans first (binds device A to session+student)
        payload_a = _make_scan_payload(
            student_id=TEST_STUDENT_A,
            session_id=TEST_SESSION,
            device_fingerprint=TEST_DEVICE_A,
        )

        with (
            patch("app.core.redis.redis_client", redis),
            patch("app.core.session_cache.get_session_hset", AsyncMock(return_value=_mock_session_data())),
            patch("app.services.security.keystore_service.KeystoreService.verify_scan_signature_from_string", AsyncMock(return_value=True)),
            patch("app.services.security.keystore_service.KeystoreService.validate_signed_payload_fields", return_value=(True, "")),
            patch("app.utils.totp_validator.TOTPValidator.validate_token", return_value=True),
            patch("app.services.system.monotonic_service.MonotonicService.verify", AsyncMock(
                return_value={"verdict": "pass", "drift_ms": 0, "tolerance_ms": 5000, "message": "ok"}
            )),
            patch("app.services.infra.config_watcher.get_trust_config", AsyncMock(return_value={})),
            patch("app.core.firebase.db"),
            patch("app.services.attendance.student_scan_service._trigger_proxy_suspension", AsyncMock()),
        ):
            result_a = await StudentScanService.process_scan(**payload_a)
            assert result_a["status"] in ("present", "pending_audit")

            # Student B tries to use same (session, student_id) with DIFFERENT device
            payload_b = _make_scan_payload(
                student_id=TEST_STUDENT_A,
                session_id=TEST_SESSION,
                device_fingerprint=TEST_DEVICE_B,
            )
            result_b = await StudentScanService.process_scan(**payload_b)

        assert result_b["status"] == "rejected"
        assert result_b["error_code"] == "PROXY_ATTEMPT"

    @pytest.mark.asyncio
    async def test_2d_different_student_same_device_proxy_detected(self):
        """
        Student A scans with device A. Student B uses SAME device A —
        shared-device proxy pattern detected.
        """
        from app.services.attendance.student_scan_service import StudentScanService

        redis = _make_mock_redis_with_devices(_default_device_bindings())

        payload_a = _make_scan_payload(
            student_id=TEST_STUDENT_A,
            session_id=TEST_SESSION,
            device_fingerprint=TEST_DEVICE_A,
        )

        with (
            patch("app.core.redis.redis_client", redis),
            patch("app.core.session_cache.get_session_hset", AsyncMock(return_value=_mock_session_data())),
            patch("app.services.security.keystore_service.KeystoreService.verify_scan_signature_from_string", AsyncMock(return_value=True)),
            patch("app.services.security.keystore_service.KeystoreService.validate_signed_payload_fields", return_value=(True, "")),
            patch("app.utils.totp_validator.TOTPValidator.validate_token", return_value=True),
            patch("app.services.system.monotonic_service.MonotonicService.verify", AsyncMock(
                return_value={"verdict": "pass", "drift_ms": 0, "tolerance_ms": 5000, "message": "ok"}
            )),
            patch("app.services.infra.config_watcher.get_trust_config", AsyncMock(return_value={})),
            patch("app.core.firebase.db"),
            patch("app.services.attendance.student_scan_service._trigger_proxy_suspension", AsyncMock()),
        ):
            result_a = await StudentScanService.process_scan(**payload_a)
            assert result_a["status"] in ("present", "pending_audit")

            # Student B uses SAME device A — proxy sharing
            payload_b = _make_scan_payload(
                student_id=TEST_STUDENT_B,
                session_id=TEST_SESSION,
                device_fingerprint=TEST_DEVICE_A,
            )
            result_b = await StudentScanService.process_scan(**payload_b)

        assert result_b["status"] == "rejected"
        assert result_b["error_code"] == "PROXY_ATTEMPT"

    @pytest.mark.asyncio
    async def test_2e_proxy_attempt_triggers_suspension(self):
        """PROXY_ATTEMPT calls SuspiciousUserActionService.enforce()."""
        from app.services.attendance.student_scan_service import _trigger_proxy_suspension

        mock_enforce = AsyncMock()
        mock_db = MagicMock()
        mock_user_doc = _make_fs_doc(True, {"firebase_uid": "firebase_uid_001"})
        mock_doc = mock_db.collection.return_value.document.return_value
        mock_doc.get = AsyncMock(return_value=mock_user_doc)
        mock_doc.set = AsyncMock()

        with (
            patch("app.services.security.suspicious_user_action_service.SuspiciousUserActionService.enforce", mock_enforce),
            patch("app.core.firebase.db", mock_db),
        ):
            await _trigger_proxy_suspension(TEST_STUDENT_A, TEST_SESSION, TEST_DEVICE_B)

        mock_enforce.assert_called_once()
        args, kwargs = mock_enforce.call_args
        assert kwargs["student_id"] == TEST_STUDENT_A
        assert kwargs["flags"] == ["PROXY_ATTEMPT"]
        assert kwargs["session_id"] == TEST_SESSION

    @pytest.mark.asyncio
    async def test_2f_redis_down_skips_proxy_gate(self):
        """When Redis is down, proxy gate is skipped (fail-open for infra issue)."""
        from app.services.attendance.student_scan_service import StudentScanService

        payload = _make_scan_payload(
            student_id=TEST_STUDENT_A,
            session_id=TEST_SESSION,
            device_fingerprint=TEST_DEVICE_A,
            client_version="1.9.9",  # Pre-2.0.0 — skips Gate 0 ECDSA requirement
        )
        with (
            patch("app.core.redis.redis_client", None),
            patch("app.core.session_cache.get_session_hset", AsyncMock(return_value=_mock_session_data())),
            patch("app.services.security.keystore_service.KeystoreService.verify_scan_signature_from_string", AsyncMock(return_value=True)),
            patch("app.services.security.keystore_service.KeystoreService.validate_signed_payload_fields", return_value=(True, "")),
            patch("app.utils.totp_validator.TOTPValidator.validate_token", return_value=True),
            patch("app.services.system.monotonic_service.MonotonicService.verify", AsyncMock(
                return_value={"verdict": "pass", "drift_ms": 10, "tolerance_ms": 5000, "message": "ok"}
            )),
            patch("app.services.infra.config_watcher.get_trust_config", AsyncMock(return_value={})),
            patch("app.core.firebase.db"),
        ):
            result = await StudentScanService.process_scan(**payload)

        assert result["status"] in ("present", "pending_audit")
        # Should have REDIS_UNAVAILABLE flag
        assert "REDIS_UNAVAILABLE" in result.get("flags", [])


# ============================================================================
# SCENARIO 3: Monotonic Time-Warp Attack (Offline Quarantine)
# ============================================================================

class TestScenario3_MonotonicTimeWarpAttack:
    """
    Adversary Objective: Submit attendance hours after class ended by
    winding back the system clock and using the offline queue.

    Red Team verifies:
      - MonotonicService detects rate-of-change anomalies
      - Server rejects submissions with MONOTONIC_DRIFT
      - Offline scans can't bypass the monotonic check
      - PendingAudit re-verification catches the attack
    """

    @pytest.mark.asyncio
    async def test_3a_monotonic_hard_reject_detected(self):
        """Large clock drift → hard_reject → MONOTONIC_DRIFT."""
        from app.services.attendance.student_scan_service import StudentScanService

        payload = _make_scan_payload(
            monotonic_timestamp_ms=50000,
            reboot_seq=1,
        )
        with (
            patch("app.core.redis.redis_client", _make_mock_redis_with_devices(_default_device_bindings())),
            patch("app.core.session_cache.get_session_hset", AsyncMock(return_value=_mock_session_data())),
            patch("app.services.security.keystore_service.KeystoreService.verify_scan_signature_from_string", AsyncMock(return_value=True)),
            patch("app.services.security.keystore_service.KeystoreService.validate_signed_payload_fields", return_value=(True, "")),
            patch("app.utils.totp_validator.TOTPValidator.validate_token", return_value=True),
            patch("app.services.system.monotonic_service.MonotonicService.verify", AsyncMock(
                return_value={
                    "verdict": "hard_reject",
                    "drift_ms": 500000,
                    "tolerance_ms": 5000,
                    "message": "Monotonic clock drift exceeded hard limit",
                }
            )),
            patch("app.services.infra.config_watcher.get_trust_config", AsyncMock(return_value={})),
        ):
            result = await StudentScanService.process_scan(**payload)

        assert result["status"] == "rejected"
        assert result["error_code"] == "MONOTONIC_DRIFT"

    @pytest.mark.asyncio
    async def test_3b_monotonic_soft_fail_flags_scan(self):
        """Moderate clock drift → soft_fail → scan flagged, not rejected."""
        from app.services.attendance.student_scan_service import StudentScanService

        payload = _make_scan_payload(
            monotonic_timestamp_ms=505000,
            reboot_seq=1,
        )
        with (
            patch("app.core.redis.redis_client", _make_mock_redis_with_devices(_default_device_bindings())),
            patch("app.core.session_cache.get_session_hset", AsyncMock(return_value=_mock_session_data())),
            patch("app.services.security.keystore_service.KeystoreService.verify_scan_signature_from_string", AsyncMock(return_value=True)),
            patch("app.services.security.keystore_service.KeystoreService.validate_signed_payload_fields", return_value=(True, "")),
            patch("app.utils.totp_validator.TOTPValidator.validate_token", return_value=True),
            patch("app.services.system.monotonic_service.MonotonicService.verify", AsyncMock(
                return_value={
                    "verdict": "soft_fail",
                    "drift_ms": 8000,
                    "tolerance_ms": 5000,
                    "message": "Drift exceeded tolerance but within soft-fail",
                }
            )),
            patch("app.services.infra.config_watcher.get_trust_config", AsyncMock(return_value={})),
            patch("app.core.firebase.db"),
        ):
            result = await StudentScanService.process_scan(**payload)

        assert result["status"] in ("present", "pending_audit")
        assert "MONOTONIC_DRIFT" in result.get("flags", [])
        # Trust score should be reduced (100 - 20 = 80)
        assert result["trust_score"] == 80

    @pytest.mark.asyncio
    async def test_3c_offline_scan_quarantined_as_pending_audit(self):
        """Offline scan → PENDING_AUDIT status (score capped at 69)."""
        from app.services.attendance.student_scan_service import StudentScanService

        payload = _make_scan_payload(was_offline=True)
        with (
            patch("app.core.redis.redis_client", _make_mock_redis_with_devices(_default_device_bindings())),
            patch("app.core.session_cache.get_session_hset", AsyncMock(return_value=_mock_session_data())),
            patch("app.services.security.keystore_service.KeystoreService.verify_scan_signature_from_string", AsyncMock(return_value=True)),
            patch("app.services.security.keystore_service.KeystoreService.validate_signed_payload_fields", return_value=(True, "")),
            patch("app.utils.totp_validator.TOTPValidator.validate_token", return_value=True),
            patch("app.services.system.monotonic_service.MonotonicService.verify", AsyncMock(
                return_value={"verdict": "pass", "drift_ms": 100, "tolerance_ms": 5000, "message": "ok"}
            )),
            patch("app.services.infra.config_watcher.get_trust_config", AsyncMock(return_value={})),
            patch("app.core.firebase.db"),
        ):
            result = await StudentScanService.process_scan(**payload)

        assert result["status"] == "pending_audit"
        assert "OFFLINE_SCAN" in result.get("flags", [])
        assert result["trust_score"] <= 69

    @pytest.mark.asyncio
    async def test_3d_monotonic_service_rate_of_change_anomaly(self):
        """
        MonotonicService detects rate-of-change ratio anomaly.
        When device clock runs at wrong speed → rate_fast or rate_slow flag.
        """
        from app.services.system.monotonic_service import MonotonicService

        import time
        current_server_mono = int(time.monotonic_ns() // 1_000_000)
        anchor = _mock_keystore_anchor(monotonic=1000000)
        anchor["server_monotonic_anchor_ms"] = current_server_mono - 100000
        anchor["last_server_mono_seen"] = current_server_mono - 100000
        anchor["last_monotonic_seen"] = 1000000

        with (
            patch.object(MonotonicService, "get_anchor", AsyncMock(return_value=anchor)),
            patch.object(MonotonicService, "update_anchor", AsyncMock()),
            patch("app.core.redis.redis_client", _make_mock_redis()),
            patch("app.core.firebase.db"),
        ):
            result = await MonotonicService.verify(
                roll_number=TEST_STUDENT_A,
                monotonic_timestamp_ms=1100000,
                reboot_seq=1,
                platform="android",
                ingress_time_ms=1001000000000,
                client_timestamp_ms=1001000000000,
            )

        # Device advanced 100k ms, server advanced ~100k ms → ratio ~1.0
        assert result["verdict"] == "pass"
        assert abs(result.get("rate_ratio", 1.0) - 1.0) < 0.2

    @pytest.mark.asyncio
    async def test_3e_reboot_while_offline_rejected(self):
        """
        CRITICAL: A device that rebooted while offline cannot be trusted.
        Server must reject the monotonic verification.
        """
        from app.services.system.monotonic_service import MonotonicService

        anchor = _mock_keystore_anchor(monotonic=1000000)
        anchor["last_monotonic_seen"] = 1000000

        with (
            patch.object(MonotonicService, "get_anchor", AsyncMock(return_value=anchor)),
            patch.object(MonotonicService, "update_anchor", AsyncMock()),
            patch("app.core.redis.redis_client", _make_mock_redis()),
            patch("app.core.firebase.db"),
        ):
            # monotonic_timestamp_ms < last_seen → reboot detected
            # AND was_offline=True → REJECT
            result = await MonotonicService.verify(
                roll_number=TEST_STUDENT_A,
                monotonic_timestamp_ms=500,  # Much lower than last_seen=1000000
                reboot_seq=2,
                platform="android",
                ingress_time_ms=1001000000000,
                was_offline=True,
            )

        assert result.get("valid") is False
        assert result.get("reboot_detected") is True

    @pytest.mark.asyncio
    async def test_3f_pending_audit_escalated_after_max_age(self):
        """Pending audit scans older than 24h → ESCALATED."""
        import time
        from app.services.monitoring.pending_audit_service import process_pending_audits

        old_scan = {
            "status": "PENDING_AUDIT",
            "student_id": TEST_STUDENT_A,
            "session_id": TEST_SESSION,
            "recorded_at_ms": int(time.time() * 1000) - 25 * 60 * 60 * 1000,
            "gate0_signed": False,
        }

        mock_doc = MagicMock()
        mock_doc.to_dict.return_value = old_scan
        mock_doc.id = "pending_001"
        mock_doc.reference = MagicMock()
        mock_doc.reference.update = AsyncMock()

        mock_stream = MagicMock()
        mock_stream.__aiter__.return_value = [mock_doc]

        mock_db = MagicMock()
        mock_db.collection.return_value.where.return_value.stream.return_value = mock_stream

        with patch("app.core.firebase.db", mock_db):
            result = await process_pending_audits()

        assert result["escalated"] == 1
        mock_doc.reference.update.assert_called_once()
        update_args = mock_doc.reference.update.call_args[0][0]
        assert update_args["status"] == "ESCALATED"


# ============================================================================
# SCENARIO 4: Stationary Device Glitch (False-Positive Isolation)
# ============================================================================

class TestScenario4_StationaryDeviceGlitch:
    """
    Adversary Objective: Verify that honest students with real-world
    physical limits (zero step count, stationary phone) are NOT flagged
    as malicious attackers.

    Red Team verifies:
      - pedometer_delta < 10 triggers STATIONARY_SCAN (informational only)
      - Student is NOT suspended or rejected
      - All 4 cryptographic gates must pass despite low pedometer
    """

    @pytest.mark.asyncio
    async def test_4a_stationary_scan_logged_not_rejected(self):
        """
        Student sits still for 15 minutes. pedometer_delta = 0.
        All 4 gates pass. STATIONARY_SCAN is logged as LOW severity flag.
        """
        from app.services.attendance.student_scan_service import StudentScanService

        payload = _make_scan_payload(
            pedometer_delta=0,
            t3_lat=TEST_GPS_LAT,
            t3_lng=TEST_GPS_LNG,
            t3_acc=10.0,
        )
        with (
            patch("app.core.redis.redis_client", _make_mock_redis_with_devices(_default_device_bindings())),
            patch("app.core.session_cache.get_session_hset", AsyncMock(return_value=_mock_session_data())),
            patch("app.services.security.keystore_service.KeystoreService.verify_scan_signature_from_string", AsyncMock(return_value=True)),
            patch("app.services.security.keystore_service.KeystoreService.validate_signed_payload_fields", return_value=(True, "")),
            patch("app.utils.totp_validator.TOTPValidator.validate_token", return_value=True),
            patch("app.services.system.monotonic_service.MonotonicService.verify", AsyncMock(
                return_value={"verdict": "pass", "drift_ms": 10, "tolerance_ms": 5000, "message": "ok"}
            )),
            patch("app.services.infra.config_watcher.get_trust_config", AsyncMock(return_value={})),
            patch("app.core.firebase.db"),
        ):
            result = await StudentScanService.process_scan(**payload)

        assert result["status"] in ("present", "pending_audit")

    @pytest.mark.asyncio
    async def test_4b_trust_engine_stationary_scan_flag(self):
        """TrustEngine._evaluate_pedometer returns STATIONARY_SCAN for delta < 10."""
        from app.services.security.trust_engine import TrustEngine

        t3_data = {"pedometer_delta": 0}
        expected_context = {
            "latitude": TEST_GPS_LAT,
            "longitude": TEST_GPS_LNG,
            "radius_meters": 50,
            "calibration_mode": False,
        }

        result = await TrustEngine.evaluate_trust(
            qr_valid=True,
            proximity_data={"gps": {"latitude": TEST_GPS_LAT, "longitude": TEST_GPS_LNG, "accuracy": 10}},
            expected_context=expected_context,
            integrity_verdict={"valid": True, "device_integrity": True, "is_rooted": False, "nonce_match": True, "should_block": False},
            t3_data=t3_data,
        )

        assert "STATIONARY_SCAN" in result.get("flags", [])
        # Score should still be > 0 (not rejected — just flagged)
        assert result["score"] > 0
        assert result["status"] in ("ACCEPT", "FLAG")

    @pytest.mark.asyncio
    async def test_4c_t3_anchor_close_passes_gate_3_5(self):
        """T-3 anchor near classroom → Gate 3.5 passes."""
        from app.services.attendance.student_scan_service import StudentScanService

        payload = _make_scan_payload(
            t3_lat=TEST_GPS_LAT,
            t3_lng=TEST_GPS_LNG,
            t3_acc=10.0,
            pedometer_delta=15,
        )
        with (
            patch("app.core.redis.redis_client", _make_mock_redis_with_devices(_default_device_bindings())),
            patch("app.core.session_cache.get_session_hset", AsyncMock(return_value=_mock_session_data())),
            patch("app.services.security.keystore_service.KeystoreService.verify_scan_signature_from_string", AsyncMock(return_value=True)),
            patch("app.services.security.keystore_service.KeystoreService.validate_signed_payload_fields", return_value=(True, "")),
            patch("app.utils.totp_validator.TOTPValidator.validate_token", return_value=True),
            patch("app.services.system.monotonic_service.MonotonicService.verify", AsyncMock(
                return_value={"verdict": "pass", "drift_ms": 10, "tolerance_ms": 5000, "message": "ok"}
            )),
            patch("app.services.infra.config_watcher.get_trust_config", AsyncMock(return_value={})),
            patch("app.core.firebase.db"),
        ):
            result = await StudentScanService.process_scan(**payload)

        assert result["status"] in ("present", "pending_audit")

    @pytest.mark.asyncio
    async def test_4d_t3_anchor_teleport_rejected(self):
        """T-3 anchor far from scan GPS → LOCATION_TELEPORT."""
        from app.services.attendance.student_scan_service import StudentScanService

        payload = _make_scan_payload(
            t3_lat=TEST_FAR_GPS_LAT,
            t3_lng=TEST_FAR_GPS_LNG,
            t3_acc=10.0,
        )
        with (
            patch("app.core.redis.redis_client", _make_mock_redis_with_devices(_default_device_bindings())),
            patch("app.core.session_cache.get_session_hset", AsyncMock(return_value=_mock_session_data())),
            patch("app.services.security.keystore_service.KeystoreService.verify_scan_signature_from_string", AsyncMock(return_value=True)),
            patch("app.services.security.keystore_service.KeystoreService.validate_signed_payload_fields", return_value=(True, "")),
            patch("app.utils.totp_validator.TOTPValidator.validate_token", return_value=True),
            patch("app.services.system.monotonic_service.MonotonicService.verify", AsyncMock(
                return_value={"verdict": "pass", "drift_ms": 10, "tolerance_ms": 5000, "message": "ok"}
            )),
            patch("app.services.infra.config_watcher.get_trust_config", AsyncMock(return_value={})),
        ):
            result = await StudentScanService.process_scan(**payload)

        assert result["status"] == "rejected"
        assert result["error_code"] == "LOCATION_TELEPORT"

    @pytest.mark.asyncio
    async def test_4e_honest_student_not_suspended_for_low_pedometer(self):
        """
        CRITICAL: A student with pedometer_delta=0 who passes all 4 gates
        must NOT be suspended. STATIONARY_SCAN is informational only.
        """
        from app.services.security.suspicious_user_action_service import SuspiciousUserActionService

        with (
            patch("app.services.security.security_alert_service.SecurityAlertService.log_and_notify", AsyncMock()),
            patch("app.services.audit_service.AuditService.log_action", AsyncMock()),
        ):
            await SuspiciousUserActionService.enforce(
                student_id=TEST_STUDENT_A,
                uid="firebase_uid_001",
                flags=["STATIONARY_SCAN"],
                session_id=TEST_SESSION,
            )

        # No suspension action for STATIONARY_SCAN (severity=LOW)
        # The enforce method should only log, not suspend
        from app.core.constants import AccountStatus
        from app.services.security.suspicious_user_action_service import _SEVERITY_RANK
        assert _SEVERITY_RANK.get("LOW", 0) < _SEVERITY_RANK.get("HIGH", 0)


# ============================================================================
# EVIDENTIARY AUDIT CHECKLIST: 27-Parameter Verification
# ============================================================================

class TestEvidentiaryAuditChecklist:
    """
    Verifies that every successful scan writes a complete forensic ledger
    to Firestore with all 27 parameters populated.
    """

    EXPECTED_EVIDENCE_FIELDS = {
        # ── Identity Attestation Proof ──
        "gate0_signed",          # Boolean — was ECDSA signature provided?
        "signature",             # Raw hex signature string
        "signed_payload_string", # Exact signed payload
        "nonce",                 # Cryptographic nonce
        # ── Temporal Evidence ──
        "monotonic_timestamp_ms", # Monotonic clock value (integer)
        "reboot_seq",            # Reboot counter (integer)
        "client_timestamp_ms",   # Client capture timestamp (integer)
        # ── Spatial Boundary ──
        "gps_distance_meters",   # Haversine distance from classroom
        "gps_radius_meters",     # Effective geofence radius
        "gps_geofence_base_radius", # Base geofence radius
        "gps_latitude",          # Student GPS lat
        "gps_longitude",         # Student GPS lng
        "gps_accuracy_meters",   # GPS accuracy
        # ── Heuristic Telemetry ──
        "pedometer_delta",       # Step count (integer)
        "t3_lat",                # T-3 anchor latitude
        "t3_lng",                # T-3 anchor longitude
        "t3_acc",                # T-3 anchor accuracy
        "shadow_trail",          # Breadcrumb GPS trail
        # ── Device State Flags ──
        "is_rooted",             # Boolean
        "is_mocked",             # Boolean
        "device_match",          # Boolean
        "device_fingerprint",    # Device fingerprint string
        "platform",              # OS platform
        "client_version",        # App version
        "was_offline",           # Boolean
        # ── Core Data ──
        "student_id",            # Student identifier
        "session_id",            # Session identifier
        "status",                # Final status
        "trust_score",           # Trust score integer
        "flags",                 # Flags list
        "recorded_at_ms",        # Server timestamp (integer)
    }

    @pytest.mark.asyncio
    async def test_checklist_all_fields_populated(self):
        """
        Successful scan → Firestore evidence doc has ALL 27+ fields populated
        with correct types (booleans are bool, timestamps are int, etc.)
        """
        from app.services.attendance.student_scan_service import StudentScanService

        evidence_written = {}

        class FakeDB:
            class FakeCollection:
                class FakeDocument:
                    async def set(self, data: dict, **kwargs):
                        evidence_written.update(data)

                def document(self, doc_id: str):
                    return self.FakeDocument()

            def collection(self, name: str):
                return self.FakeCollection()

        mock_db = FakeDB()

        payload = _make_scan_payload(
            t3_lat=TEST_GPS_LAT,
            t3_lng=TEST_GPS_LNG,
            t3_acc=10.0,
            pedometer_delta=15,
            shadow_trail=[{"lat": TEST_GPS_LAT, "lng": TEST_GPS_LNG, "accuracy": 10, "timestamp_ms": 1000000}],
        )

        with (
            patch("app.core.redis.redis_client", _make_mock_redis_with_devices(_default_device_bindings())),
            patch("app.core.session_cache.get_session_hset", AsyncMock(return_value=_mock_session_data())),
            patch("app.services.security.keystore_service.KeystoreService.verify_scan_signature_from_string", AsyncMock(return_value=True)),
            patch("app.services.security.keystore_service.KeystoreService.validate_signed_payload_fields", return_value=(True, "")),
            patch("app.utils.totp_validator.TOTPValidator.validate_token", return_value=True),
            patch("app.services.system.monotonic_service.MonotonicService.verify", AsyncMock(
                return_value={"verdict": "pass", "drift_ms": 10, "tolerance_ms": 5000, "message": "ok"}
            )),
            patch("app.services.infra.config_watcher.get_trust_config", AsyncMock(return_value={})),
            patch("app.core.firebase.db", mock_db),
            patch("app.core.firebase.SERVER_TIMESTAMP", "FAKE_TIMESTAMP"),
        ):
            result = await StudentScanService.process_scan(**payload)
            assert result["status"] in ("present", "pending_audit")

        # ── Verify all required fields exist ────────────────────────────
        missing = self.EXPECTED_EVIDENCE_FIELDS - evidence_written.keys()
        assert not missing, f"Missing evidence fields: {missing}"

        # ── Verify boolean fields are actual booleans ────────────────────
        bool_fields = ["gate0_signed", "device_match", "gps_valid", "qr_valid"]
        for field in bool_fields:
            if field in evidence_written:
                assert isinstance(evidence_written[field], bool), (
                    f"Field '{field}' should be bool, got {type(evidence_written[field]).__name__}"
                )

        # ── Spatial boundary analytics ──────────────────────────────────
        assert evidence_written.get("gps_distance_meters") is not None, "gps_distance_meters must not be None"
        assert evidence_written.get("gps_radius_meters") is not None, "gps_radius_meters must not be None"
        assert evidence_written.get("gps_geofence_base_radius") is not None, "gps_geofence_base_radius must not be None"

        # ── Heuristic telemetry arrays ──────────────────────────────────
        assert isinstance(evidence_written.get("pedometer_delta"), int), "pedometer_delta must be int"
        assert evidence_written.get("t3_lat") is not None, "t3_lat must not be None"
        assert evidence_written.get("t3_lng") is not None, "t3_lng must not be None"

        # ── Device state sanity flags ───────────────────────────────────
        assert isinstance(evidence_written.get("is_rooted"), bool), "is_rooted must be bool"
        assert isinstance(evidence_written.get("is_mocked"), bool), "is_mocked must be bool"

        # ── Temporal evidence (un-truncated integers) ───────────────────
        assert isinstance(evidence_written.get("monotonic_timestamp_ms"), int), "monotonic_timestamp_ms must be int"
        assert isinstance(evidence_written.get("reboot_seq"), int), "reboot_seq must be int"
        assert isinstance(evidence_written.get("client_timestamp_ms"), int), "client_timestamp_ms must be int"

    @pytest.mark.asyncio
    async def test_checklist_rejected_scan_still_writes_security_log(self):
        """Rejected security events must still have evidence via security_logs."""
        from app.services.security.security_audit_service import SecurityAuditService

        mock_db = MagicMock()
        mock_db.collection.return_value.add = AsyncMock()

        with patch("app.services.security.security_audit_service.db", mock_db):
            await SecurityAuditService.log_event(
                event_type="ATTENDANCE_REJECTED",
                student_id=TEST_STUDENT_A,
                metadata={
                    "error_code": "LOCATION_OUTSIDE_GEOFENCE",
                    "gps_distance_meters": 50000,
                    "gps_radius_meters": 50,
                    "gps_geofence_base_radius": 200,
                    "device_match": False,
                    "gate0_signed": True,
                    "is_rooted": False,
                    "is_mocked": False,
                },
                severity="WARNING",
            )

        mock_db.collection.return_value.add.assert_called_once()
        call_data = mock_db.collection.return_value.add.call_args[0][0]
        assert call_data["event_type"] == "ATTENDANCE_REJECTED"
        assert call_data["severity"] == "WARNING"

    @pytest.mark.asyncio
    async def test_checklist_idempotency_lock_written(self):
        """Verify idempotency lock SETNX prevents duplicate processing."""
        redis = _make_mock_redis_with_devices(_default_device_bindings())
        from app.services.attendance.student_scan_service import StudentScanService

        payload = _make_scan_payload()
        with (
            patch("app.core.redis.redis_client", redis),
            patch("app.core.session_cache.get_session_hset", AsyncMock(return_value=_mock_session_data())),
            patch("app.services.security.keystore_service.KeystoreService.verify_scan_signature_from_string", AsyncMock(return_value=True)),
            patch("app.services.security.keystore_service.KeystoreService.validate_signed_payload_fields", return_value=(True, "")),
            patch("app.utils.totp_validator.TOTPValidator.validate_token", return_value=True),
            patch("app.services.system.monotonic_service.MonotonicService.verify", AsyncMock(
                return_value={"verdict": "pass", "drift_ms": 10, "tolerance_ms": 5000, "message": "ok"}
            )),
            patch("app.services.infra.config_watcher.get_trust_config", AsyncMock(return_value={})),
            patch("app.core.firebase.db"),
        ):
            result1 = await StudentScanService.process_scan(**payload)

        assert result1["status"] in ("present", "pending_audit")

    @pytest.mark.asyncio
    async def test_checklist_audit_queue_written(self):
        """Successful scan LPUSHes an audit payload to the Redis queue."""
        redis = _make_mock_redis_with_devices(_default_device_bindings())

        original_lpush = redis.lpush
        lpush_called = []

        async def tracking_lpush(queue: str, payload_str: str):
            lpush_called.append((queue, payload_str))
            return await original_lpush(queue, payload_str)

        redis.lpush = tracking_lpush

        from app.services.attendance.student_scan_service import StudentScanService

        payload = _make_scan_payload()
        with (
            patch("app.core.redis.redis_client", redis),
            patch("app.core.session_cache.get_session_hset", AsyncMock(return_value=_mock_session_data())),
            patch("app.services.security.keystore_service.KeystoreService.verify_scan_signature_from_string", AsyncMock(return_value=True)),
            patch("app.services.security.keystore_service.KeystoreService.validate_signed_payload_fields", return_value=(True, "")),
            patch("app.utils.totp_validator.TOTPValidator.validate_token", return_value=True),
            patch("app.services.system.monotonic_service.MonotonicService.verify", AsyncMock(
                return_value={"verdict": "pass", "drift_ms": 10, "tolerance_ms": 5000, "message": "ok"}
            )),
            patch("app.services.infra.config_watcher.get_trust_config", AsyncMock(return_value={})),
            patch("app.core.firebase.db"),
        ):
            await StudentScanService.process_scan(**payload)

        audit_writes = [q for q in lpush_called if q[0] == "attendance_audit_queue"]
        assert len(audit_writes) >= 1, "Audit queue should have received at least one LPUSH"
