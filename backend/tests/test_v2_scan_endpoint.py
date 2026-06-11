"""
V2 Scan Endpoint — End-to-End QR Attendance Test.

Simulates the complete mobile → server flow:
  Act 1 — Session state setup (Redis hydration like ignition_service)
  Act 2 — QR generation (TOTP signed token as SmartBoard produces)
  Act 3 — Mobile sends scan via V2 endpoint
  Act 4 — Server validates (ECDSA + TOTP + device + GPS) → attendance recorded

Every field the mobile sends is exercised including T-3 anchor and shadow trail.
"""

import asyncio
import base64
import hashlib
import hmac as _hmac
import json
import logging
import os
import struct
import sys
import time
from collections import Counter
from unittest.mock import AsyncMock, MagicMock, PropertyMock, patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.services.auth.token_validator import (
    V7_SID_HASH_LEN,
    V7_HMAC_LEN,
)
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

import pytest
from fastapi import Request

from app.schemas.scan_schema import ScanV2MobileRequest, ShadowTrailPoint
from app.utils.totp_validator import TOTPValidator

logger = logging.getLogger(__name__)

# ── Test constants ──────────────────────────────────────────────────────────
HALF1 = "test_half1_abc123def456"
HARDWARE_ID = "test_board_mac_001"
FULL_SECRET = TOTPValidator.derive_full_secret(HALF1, HARDWARE_ID)
SESSION_ID = "v2_test_session_20260525_01"
BOARD_ID = "v2_board_CS101"
SECTION_ID = "v2_section_CSE_A"
CLASSROOM_ID = "v2_room_301"
STUDENT_ID = "23n31a6601"
STUDENT_NAME = "Test Student"
GEOFENCE_LAT = "17.3850"
GEOFENCE_LNG = "78.4867"
GEOFENCE_RADIUS = "50"


# ── Smart Redis Mock (same pattern as test_end_to_end_lifecycle) ────────────
class SmartRedisMock:
    def __init__(self):
        self.hashes = {}
        self.strings = {}
        self.redis_sets = {}
        self.counters = {}
        self.call_counts = Counter()
        self.lists = {}

    async def hset(self, key, mapping=None):
        self.call_counts["hset"] += 1
        if key not in self.hashes:
            self.hashes[key] = {}
        self.hashes[key].update(mapping or {})
        return len(mapping or {})

    async def hgetall(self, key):
        self.call_counts["hgetall"] += 1
        return dict(self.hashes.get(key, {}))

    async def hget(self, key, field):
        self.call_counts["hget"] += 1
        return self.hashes.get(key, {}).get(field)

    async def set(self, key, value, ex=None, nx=False):
        self.call_counts["set"] += 1
        if nx and key in self.strings:
            return False
        self.strings[key] = value
        return True

    async def get(self, key):
        self.call_counts["get"] += 1
        return self.strings.get(key)

    async def setnx(self, key, value):
        self.call_counts["setnx"] += 1
        if key not in self.strings:
            self.strings[key] = value
            return 1
        return 0

    async def delete(self, *keys):
        self.call_counts["delete"] += 1
        count = 0
        for key in keys:
            self.hashes.pop(key, None)
            self.strings.pop(key, None)
            self.redis_sets.pop(key, None)
            count += 1
        return count

    async def incr(self, key):
        self.call_counts["incr"] += 1
        self.counters[key] = self.counters.get(key, 0) + 1
        return self.counters[key]

    async def expire(self, key, ttl):
        self.call_counts["expire"] += 1
        return True

    async def sadd(self, key, *members):
        self.call_counts["sadd"] += 1
        if key not in self.redis_sets:
            self.redis_sets[key] = set()
        self.redis_sets[key].update(members)
        return len(members)

    async def scard(self, key):
        self.call_counts["scard"] += 1
        return len(self.redis_sets.get(key, set()))

    async def srem(self, key, *members):
        self.call_counts["srem"] += 1
        return 1

    async def smembers(self, key):
        self.call_counts["smembers"] += 1
        raw = self.redis_sets.get(key)
        if raw is None:
            return set()
        return set(raw)

    async def lpush(self, key, value):
        self.call_counts["lpush"] += 1
        if key not in self.lists:
            self.lists[key] = []
        self.lists[key].insert(0, value)
        return 1

    async def publish(self, channel, message):
        self.call_counts["publish"] += 1
        return 1

    def pipeline(self):
        mock_pipe = AsyncMock()
        mock_pipe.hset.return_value = mock_pipe
        mock_pipe.sadd.return_value = mock_pipe
        mock_pipe.expire.return_value = mock_pipe
        mock_pipe.set.return_value = mock_pipe
        mock_pipe.delete.return_value = mock_pipe
        mock_pipe.execute.return_value = [True]
        return mock_pipe

    async def ping(self):
        return True

    async def close(self):
        pass


@pytest.fixture
def mock_redis():
    """Create fresh Redis mock for each test."""
    return SmartRedisMock()


@pytest.fixture
def mock_firestore():
    """Mock Firestore db for student_attendance writes and v7 session resolution."""
    with (
        patch("app.api.v2.attendance.db") as mock_db,
        patch("app.core.firebase.db") as mock_core_db,
    ):
        mock_collection = MagicMock()
        mock_doc = MagicMock()
        mock_doc.set = AsyncMock()
        mock_collection.document.return_value = mock_doc
        mock_db.collection.return_value = mock_collection
        mock_core_db.collection.return_value = mock_collection
        yield mock_db, mock_core_db


class MockRequest:
    """Minimal Request mock for FastAPI endpoint."""
    def __init__(self):
        self.state = type("state", (), {"ingress_time": time.time()})()


@pytest.mark.asyncio
class TestV2ScanEndpoint:

    async def setup_session_state(self, mock_redis):
        """Act 1: Hydrate Redis state like ignition_service would.

        Sets up session:{id} HSET + devices:{id} HASH + roster:{id} SET.
        """
        session_hset = {
            "session_secret_half1": HALF1,
            "hardware_id": HARDWARE_ID,
            "lat": GEOFENCE_LAT,
            "lng": GEOFENCE_LNG,
            "radius": GEOFENCE_RADIUS,
            "expected_count": "60",
        }
        await mock_redis.hset(f"session:{SESSION_ID}", mapping=session_hset)
        await mock_redis.expire(f"session:{SESSION_ID}", 7200)

        device_map = {STUDENT_ID: f"fp_{STUDENT_ID}"}
        for i in range(59):
            sid = f"student_{i:03d}"
            device_map[sid] = f"fp_{sid}"
        await mock_redis.hset(f"devices:{SESSION_ID}", mapping=device_map)
        await mock_redis.expire(f"devices:{SESSION_ID}", 7200)

        await mock_redis.set(f"board:session:{BOARD_ID}", SESSION_ID, ex=7200)

        logger.info("  ✓ Session %s hydrated in Redis", SESSION_ID)
        return mock_redis

    def make_qr_token(self) -> str:
        """Act 2: Generate a TOTP signed QR token like the SmartBoard does.

        SmartBoard produces: IATT::<base64_payload>::<hex_hmac>
        Server uses: content|hmac format for TOTPValidator
        """
        timestamp_s = int(time.time())
        payload = f"{SESSION_ID}|{timestamp_s * 1000}"
        sig = TOTPValidator.generate_signed_token(FULL_SECRET, timestamp_s)
        return sig

    def make_mobile_request(self, qr_token: str) -> ScanV2MobileRequest:
        """Act 3: Build the exact payload the mobile app sends."""
        parts = qr_token.split("|", 1)
        timestamp_part = parts[0]
        hmac_part = parts[1] if len(parts) > 1 else ""
        encoded_payload = timestamp_part

        return ScanV2MobileRequest(
            student_id=STUDENT_ID,
            student_name=STUDENT_NAME,
            session_id=SESSION_ID,
            qr_payload=encoded_payload,
            qr_signature=hmac_part,
            gps_latitude=17.3851,
            gps_longitude=78.4868,
            gps_accuracy=4.5,
            device_fingerprint=f"fp_{STUDENT_ID}",
            timestamp=int(time.time() * 1000),
            is_offline=False,
            monotonic_timestamp=int(time.time() * 1000),
            crypto_signature=None,
            keystore_public_key=None,
            nonce="test_nonce_123",
            biometric_verified=True,
            client_request_id=f"scan_{int(time.time() * 1000)}_{STUDENT_ID}",
            signed_payload_string=None,
            is_v7=False,
            t3_lat=17.3850,
            t3_lng=78.4867,
            t3_acc=3.0,
            anchor_step_count=4500,
            pedometer_delta=8,
            t3_timestamp_ms=int(time.time() * 1000) - 180000,
            shadow_trail=[
                ShadowTrailPoint(lat=17.3852, lng=78.4869, accuracy=5.0, timestamp_ms=int(time.time() * 1000) - 120000),
            ],
        )

    async def test_v2_scan_end_to_end(self, mock_redis, mock_firestore):
        """Full flow: state setup → QR gen → mobile scan → validation → record."""
        mock_db, _mock_core_db = mock_firestore

        # ── Act 1: Setup Redis state ─────────────────────────────────
        logger.info("=" * 60)
        logger.info("ACT 1 — Session State Setup")
        logger.info("=" * 60)
        await self.setup_session_state(mock_redis)
        logger.info("")

        # ── Act 2: Generate QR token ─────────────────────────────────
        logger.info("ACT 2 — QR Token Generation")
        logger.info("=" * 60)
        qr_token = self.make_qr_token()
        assert "|" in qr_token, "QR token should contain pipe separator"
        logger.info("  ✓ QR token generated: %s... (%d chars)", qr_token[:50], len(qr_token))
        logger.info("")

        # ── Act 3: Build mobile request ──────────────────────────────
        logger.info("ACT 3 — Mobile Request Assembly")
        logger.info("=" * 60)
        mobile_req = self.make_mobile_request(qr_token)
        assert mobile_req.client_request_id != "", "client_request_id should be set"
        assert mobile_req.t3_lat != 0, "T-3 anchor lat should be set"
        assert mobile_req.shadow_trail is not None, "Shadow trail should be present"
        logger.info("  ✓ Mobile request built with %d evidence fields", len(mobile_req.model_dump()))
        logger.info("")

        # ── Act 4: V2 Scan via endpoint ──────────────────────────────
        logger.info("ACT 4 — V2 Attendance Scan")
        logger.info("=" * 60)

        from app.api.v2.attendance import v2_attendance_scan

        mock_raw_request = MagicMock(spec=Request)
        mock_raw_request.state.ingress_time = time.time()
        mock_raw_request.headers = {}

        with (
            patch("app.api.v2.attendance.redis_client", mock_redis),
            patch("app.core.redis.redis_client", mock_redis),
            patch("app.core.redis.redis_client", mock_redis),
        ):
            result = await v2_attendance_scan(
                request=mobile_req,
                raw_request=mock_raw_request,
                idempotency_key=mobile_req.client_request_id,
                x_device_id=None,
            )

        logger.info("")
        logger.info("  ┌─────────────────────────────────────────────────────────┐")
        logger.info("  │                  V2 SCAN RESULT                         │")
        logger.info("  ├─────────────────────────────────────────────────────────┤")
        logger.info("  │  Status:      %-30s  │", result.get("status"))
        logger.info("  │  Student:     %-30s  │", result.get("student_id"))
        logger.info("  │  Trust Score: %-30d  │", result.get("trust_score", 0))
        logger.info("  │  Flags:       %-30s  │", result.get("flags", []))
        logger.info("  │  Message:     %-30s  │", result.get("message", ""))
        logger.info("  └─────────────────────────────────────────────────────────┘")
        logger.info("")

        # ── Assertions ────────────────────────────────────────────────
        assert result.get("status") in ("present", "pending_audit"), \
            f"Expected present/pending_audit, got {result.get('status')}"
        assert result.get("student_id") == STUDENT_ID
        assert result["trust_score"] >= 0

        # ── Verify Firestore write ─────────────────────────────────────
        firestore_doc = mock_db.collection.return_value.document.return_value
        assert firestore_doc.set.call_count == 2
        written_data = firestore_doc.set.call_args_list[1][0][0]
        assert written_data["student_id"] == STUDENT_ID, "Firestore record has wrong student_id"
        assert written_data["device_fingerprint"] == f"fp_{STUDENT_ID}"
        assert written_data["client_request_id"] == mobile_req.client_request_id
        assert written_data["t3_lat"] == 17.3850, "T-3 anchor lat not written"
        assert written_data["shadow_trail"] is not None, "Shadow trail not written"
        assert written_data["biometric_verified"] is True, "Biometric flag not written"
        assert written_data["keystore_public_key"] is None, "Keystore key not present"

        # ── Verify Redis state ─────────────────────────────────────────
        present_set = await mock_redis.smembers(f"present_students:{SESSION_ID}")
        assert STUDENT_ID in present_set, "Student should be in present_students set"
        logger.info("  ✓ Student in present_students Redis set")
        logger.info("")

        logger.info("=" * 60)
        logger.info("  ✅ V2 END-TO-END SCAN PASSED")
        logger.info("=" * 60)

    async def test_v2_scan_rejects_missing_session(self, mock_redis):
        """Scan against a non-existent session should be rejected."""
        mobile_req = ScanV2MobileRequest(
            student_id=STUDENT_ID,
            session_id="nonexistent_session",
            qr_payload=f"no_session|{int(time.time() * 1000)}",
            qr_signature="fake_sig",
            gps_latitude=17.385,
            gps_longitude=78.486,
            device_fingerprint=f"fp_{STUDENT_ID}",
            timestamp=int(time.time() * 1000),
            client_request_id=f"fail_{int(time.time())}",
        )

        from app.api.v2.attendance import v2_attendance_scan

        mock_raw_request = MagicMock(spec=Request)
        mock_raw_request.state.ingress_time = time.time()
        mock_raw_request.headers = {}

        with (
            patch("app.api.v2.attendance.redis_client", mock_redis),
            patch("app.core.redis.redis_client", mock_redis),
            patch("app.core.redis.redis_client", mock_redis),
        ):
            result = await v2_attendance_scan(
                request=mobile_req,
                raw_request=mock_raw_request,
                idempotency_key=mobile_req.client_request_id,
                x_device_id=None,
            )

        assert result.get("status") == "rejected", \
            f"Expected rejected, got {result.get('status')}"
        assert "not found" in result.get("message", "").lower(), \
            f"Expected session not found message, got {result.get('message')}"
        logger.info("  ✓ Non-existent session correctly rejected")

    async def test_v2_scan_iatt_format(self, mock_redis, mock_firestore):
        """Real IATT QR format: base64_payload|HMAC_over_base64.

        SmartBoard produces: IATT::<base64(session_id|ts_ms|nonce)>::<hex_hmac>
        The HMAC is computed over the base64 string, NOT the decoded content.
        This test verifies the V2 endpoint's inline HMAC verification path.
        """
        mock_db, _mock_core_db = mock_firestore
        await self.setup_session_state(mock_redis)

        # Build a real IATT QR like SmartBoard does
        timestamp_s = int(time.time())
        timestamp_ms = timestamp_s * 1000
        nonce = "test_nonce_456"
        raw_payload = f"{SESSION_ID}|{timestamp_ms}|{nonce}"
        payload_b64 = base64.urlsafe_b64encode(raw_payload.encode("utf-8")).decode("utf-8")
        qr_hmac = _hmac.new(
            FULL_SECRET.encode("utf-8"),
            payload_b64.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()

        mobile_req = ScanV2MobileRequest(
            student_id=STUDENT_ID,
            student_name=STUDENT_NAME,
            session_id=SESSION_ID,
            qr_payload=payload_b64,
            qr_signature=qr_hmac,
            gps_latitude=17.3851,
            gps_longitude=78.4868,
            gps_accuracy=4.5,
            device_fingerprint=f"fp_{STUDENT_ID}",
            timestamp=timestamp_ms,
            is_offline=False,
            monotonic_timestamp=timestamp_ms,
            crypto_signature=None,
            keystore_public_key=None,
            nonce=nonce,
            biometric_verified=True,
            client_request_id=f"scan_iatt_{timestamp_ms}",
            signed_payload_string=None,
            is_v7=False,
            t3_lat=17.3850,
            t3_lng=78.4867,
            t3_acc=3.0,
            anchor_step_count=4500,
            pedometer_delta=8,
            t3_timestamp_ms=timestamp_ms - 180000,
            shadow_trail=[
                ShadowTrailPoint(lat=17.3852, lng=78.4869, accuracy=5.0, timestamp_ms=timestamp_ms - 120000),
            ],
        )

        from app.api.v2.attendance import v2_attendance_scan

        mock_raw_request = MagicMock(spec=Request)
        mock_raw_request.state.ingress_time = time.time()
        mock_raw_request.headers = {}

        with (
            patch("app.api.v2.attendance.redis_client", mock_redis),
            patch("app.core.redis.redis_client", mock_redis),
            patch("app.core.redis.redis_client", mock_redis),
        ):
            result = await v2_attendance_scan(
                request=mobile_req,
                raw_request=mock_raw_request,
                idempotency_key=mobile_req.client_request_id,
                x_device_id=None,
            )

        assert result.get("status") in ("present", "pending_audit"), \
            f"IATT QR expected present, got {result.get('status')}: {result.get('message')}"
        assert result.get("student_id") == STUDENT_ID
        assert result["trust_score"] >= 0

        firestore_doc = mock_db.collection.return_value.document.return_value
        assert firestore_doc.set.call_count == 2
        written_data = firestore_doc.set.call_args_list[1][0][0]
        assert written_data["student_id"] == STUDENT_ID
        assert written_data["qr_payload"] == payload_b64
        assert written_data["qr_signature"] == qr_hmac
        logger.info("  ✓ IATT QR format successfully verified through V2 endpoint")

    async def test_v2_scan_with_crypto_signature_no_enrolled_key(self, mock_redis, mock_firestore):
        """Scan with crypto_signature + signed_payload_string but NO enrolled keystore key.

        Uses v6.x IATT format (which Gate 1 understands) so the test proves
        Gate 0 skipping specifically, not v7 format issues.

        Before fix: Gate 0 FAILED because signature_provided=True triggered
        Firestore keystore lookup → no key found → rejected.

        After fix: Gate 0 SKIPPED (client_version=None, not required),
        proceeds to Gate 1 (HMAC TOTP) → Gate 2 (device) → Gate 3 (GPS) → present.
        """
        mock_db, _mock_core_db = mock_firestore

        # Generate ECDSA key pair for crypto_signature
        private_key = ec.generate_private_key(ec.SECP256R1())
        public_key = private_key.public_key()
        pub_key_bytes = public_key.public_bytes(
            encoding=serialization.Encoding.DER,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        keystore_pubkey_b64 = base64.b64encode(pub_key_bytes).decode("utf-8")

        await self.setup_session_state(mock_redis)

        # Build IATT QR like test_v2_scan_iatt_format (v6.x format — Gate 1 compatible)
        timestamp_s = int(time.time())
        timestamp_ms = timestamp_s * 1000
        nonce = "test_nonce_789"
        raw_payload = f"{SESSION_ID}|{timestamp_ms}|{nonce}"
        payload_b64 = base64.urlsafe_b64encode(raw_payload.encode("utf-8")).decode("utf-8")
        qr_hmac = _hmac.new(
            FULL_SECRET.encode("utf-8"),
            payload_b64.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()

        # signed_payload_string for inline ECDSA
        signed_payload_string = f"{SESSION_ID}|{STUDENT_ID}|{nonce}|17.3851|78.4868|{timestamp_ms}|android"
        crypto_sig = base64.b64encode(
            private_key.sign(signed_payload_string.encode("utf-8"), ec.ECDSA(hashes.SHA256()))
        ).decode("utf-8")

        mobile_req = ScanV2MobileRequest(
            student_id=STUDENT_ID,
            student_name=STUDENT_NAME,
            session_id=SESSION_ID,
            qr_payload=payload_b64,
            qr_signature=qr_hmac,
            gps_latitude=17.3851,
            gps_longitude=78.4868,
            gps_accuracy=4.5,
            device_fingerprint=f"fp_{STUDENT_ID}",
            timestamp=timestamp_ms,
            is_offline=False,
            monotonic_timestamp=timestamp_ms,
            crypto_signature=crypto_sig,
            keystore_public_key=keystore_pubkey_b64,
            nonce=nonce,
            biometric_verified=True,
            client_request_id=f"scan_sig_no_key_{timestamp_ms}",
            signed_payload_string=signed_payload_string,
            is_v7=False,
            t3_lat=17.3850,
            t3_lng=78.4867,
            t3_acc=3.0,
            anchor_step_count=4500,
            pedometer_delta=8,
            t3_timestamp_ms=timestamp_ms - 180000,
            shadow_trail=[
                ShadowTrailPoint(lat=17.3852, lng=78.4869, accuracy=5.0, timestamp_ms=timestamp_ms - 120000),
            ],
        )

        from app.api.v2.attendance import v2_attendance_scan

        mock_raw_request = MagicMock(spec=Request)
        mock_raw_request.state.ingress_time = time.time()
        mock_raw_request.headers = {}

        with (
            patch("app.api.v2.attendance.redis_client", mock_redis),
            patch("app.core.redis.redis_client", mock_redis),
            patch("app.core.redis.redis_client", mock_redis),
        ):
            result = await v2_attendance_scan(
                request=mobile_req,
                raw_request=mock_raw_request,
                idempotency_key=mobile_req.client_request_id,
                x_device_id=None,
            )

        # Should NOT be rejected — Gate 0 should be skipped, Gate 1-3.5 pass
        assert result.get("status") != "rejected", \
            f"Scan was rejected: {result.get('message')} (flags={result.get('flags')})"
        assert result.get("status") in ("present", "pending_audit"), \
            f"Expected present/pending_audit, got {result.get('status')}"
        assert result.get("student_id") == STUDENT_ID
        assert result["trust_score"] >= 70, \
            f"Trust score too low: {result.get('trust_score')}"
        logger.info("  ✅ Scan with crypto_sig + no enrolled key PASSED: status=%s trust=%d flags=%s",
                     result.get("status"), result.get("trust_score", 0), result.get("flags", []))
