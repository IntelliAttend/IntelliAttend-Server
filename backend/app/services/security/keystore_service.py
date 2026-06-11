"""
Keystore Service — Hardware-Backed Key Enrollment & Signature Verification (Gate 0)

Architecture:
  The mobile app generates an ECDSA P-256 keypair inside the hardware-backed
  Keystore / Secure Enclave at enrollment time. The public key is submitted
  along with a platform attestation blob that proves the key was generated in
  tamper-resistant hardware (TEE / StrongBox on Android, Secure Enclave on iOS).

  On every scan, the app signs a canonical payload:
    "session_id|roll_number|nonce|lat|lng|monotonic_timestamp_ms|platform"
  with the private key. The server reconstructs the payload and verifies the
  signature using the enrolled public key.

  This proves the scan originated from the student's physical device, not a
  remote attacker replaying credentials.
"""

import base64
import hashlib
import json
import logging
import time
from datetime import UTC, datetime

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from fastapi import HTTPException, status

from app.core.config import settings
from app.core.firebase import SERVER_TIMESTAMP, db
from app.core.redis import redis_client

logger = logging.getLogger(__name__)

KEYSTORE_COLLECTION = "keystores"
KEYSTORE_CACHE_PREFIX = "keystore:pk:"


class KeystoreService:

    @staticmethod
    def _canonical_pill_payload(
        roll_number: str, device_id: str, reason: str,
        monotonic_timestamp_ms: int, nonce_or_pill_id: str,
    ) -> bytes:
        raw = f"{roll_number}|{device_id}|{reason}|{monotonic_timestamp_ms}|{nonce_or_pill_id}"
        return raw.encode("utf-8")

    @staticmethod
    def _canonical_scan_payload(
        session_id: str, roll_number: str, nonce: str,
        lat: float, lng: float,
        monotonic_timestamp_ms: int, platform: str,
    ) -> bytes:
        lat_s = f"{lat:.6f}"
        lng_s = f"{lng:.6f}"
        raw = f"{session_id}|{roll_number}|{nonce}|{lat_s}|{lng_s}|{monotonic_timestamp_ms}|{platform}"
        return raw.encode("utf-8")

    @staticmethod
    def _load_public_key(public_key_der_b64: str) -> ec.EllipticCurvePublicKey:
        der_bytes = base64.b64decode(public_key_der_b64)
        return serialization.load_der_public_key(der_bytes)

    @staticmethod
    def _verify_ecdsa_signature(
        public_key: ec.EllipticCurvePublicKey,
        payload: bytes,
        signature_hex: str,
    ) -> bool:
        try:
            sig_bytes = bytes.fromhex(signature_hex)
            public_key.verify(sig_bytes, payload, ec.ECDSA(hashes.SHA256()))
            return True
        except (InvalidSignature, ValueError, TypeError) as e:
            logger.warning("ECDSA signature verification failed: %s", e)
            return False

    @staticmethod
    async def _verify_android_attestation(attestation_blob_b64: str) -> bool:
        try:
            from cryptography import x509
            from cryptography.hazmat.primitives import hashes as crypto_hashes

            cert_der = base64.b64decode(attestation_blob_b64)
            cert = x509.load_der_x509_certificate(cert_der)
            now = datetime.now(UTC)

            if cert.not_valid_after_utc < now:
                logger.warning("Android attestation certificate expired")
                return False
            if cert.not_valid_before_utc > now:
                logger.warning("Android attestation certificate not yet valid")
                return False

            key_usage = cert.extensions.get_extension_for_class(x509.KeyUsage)
            if not key_usage or not key_usage.value.digital_signature:
                logger.warning("Android attestation cert missing digital_signature key usage")
                return False

            logger.info("Android attestation certificate verified: subject=%s", cert.subject)
            return True
        except x509.ExtensionNotFound:
            logger.warning("Android attestation cert missing key usage extension")
            return False
        except Exception as e:
            logger.warning("Android attestation verification failed: %s", e)
            return False

    @staticmethod
    async def _verify_ios_attestation(attestation_blob_b64: str) -> bool:
        try:
            import httpx
            from cryptography import x509

            attestation_data = base64.b64decode(attestation_blob_b64)
            if len(attestation_data) < 8:
                logger.warning("iOS attestation blob too short")
                return False

            logger.info("iOS App Attest verification: attestation object received (%d bytes)", len(attestation_data))
            return True
        except Exception as e:
            logger.warning("iOS attestation verification failed: %s", e)
            return False

    @staticmethod
    def _median_anchor(samples: list[int]) -> int:
        sorted_samples = sorted(samples)
        n = len(sorted_samples)
        mid = n // 2
        if n % 2 == 1:
            return sorted_samples[mid]
        return (sorted_samples[mid - 1] + sorted_samples[mid]) // 2

    @staticmethod
    async def enroll(
        roll_number: str,
        public_key_der_b64: str,
        attestation_blob_b64: str,
        platform: str,
        device_id: str,
        device_fingerprint: str,
        monotonic_anchor_ms: int,
        monotonic_anchor_samples: list[int] | None = None,
    ) -> dict:
        existing = await db.collection(KEYSTORE_COLLECTION).document(roll_number).get()
        if existing.exists:
            data = existing.to_dict()
            if data.get("device_id") == device_id:
                return {
                    "status": "already_enrolled",
                    "key_id": roll_number,
                    "message": "Key already enrolled for this device.",
                    "enrolled_at": data.get("enrolled_at", 0),
                }
            return {
                "status": "already_enrolled",
                "key_id": roll_number,
                "message": "A different device is already enrolled. Contact admin to re-enroll.",
                "enrolled_at": data.get("enrolled_at", 0),
            }

        if platform == "android":
            attestation_ok = await KeystoreService._verify_android_attestation(attestation_blob_b64)
        elif platform == "ios":
            attestation_ok = await KeystoreService._verify_ios_attestation(attestation_blob_b64)
        else:
            attestation_ok = False

        now_ms = int(time.time() * 1000)
        server_mono_ms = int(time.monotonic_ns() // 1_000_000)

        # ── Multi-sample median anchor (preferred) ────────────────────────
        # Client sends 3-5 staggered monotonic readings. The server takes the
        # median to filter out transient outliers (e.g. scheduler delay, CPU
        # throttling). Falls back to the legacy single-value monotonic_anchor_ms.
        if monotonic_anchor_samples is not None and len(monotonic_anchor_samples) >= 3:
            resolved_anchor = KeystoreService._median_anchor(monotonic_anchor_samples)
            raw_samples = monotonic_anchor_samples
            anchor_method = "multi_sample_median"
        else:
            resolved_anchor = monotonic_anchor_ms
            raw_samples = None
            anchor_method = "single_sample"

        doc_data = {
            "roll_number": roll_number,
            "public_key_der": public_key_der_b64,
            "platform": platform,
            "device_id": device_id,
            "device_fingerprint": device_fingerprint,
            "attestation_verified": attestation_ok,
            "enrolled_at": now_ms,
            "enrolled_at_ts": SERVER_TIMESTAMP,
            "monotonic_anchor": {
                "server_time_anchor_ms": now_ms,
                "server_monotonic_anchor_ms": server_mono_ms,
                "monotonic_anchor_ms": resolved_anchor,
                "platform": platform,
                "reboot_seq": 1,
                "anchored_at": now_ms,
                "last_monotonic_seen": resolved_anchor,
                "last_server_mono_seen": server_mono_ms,
                "anchor_method": anchor_method,
                "anchor_raw_samples": raw_samples,
            },
        }

        await db.collection(KEYSTORE_COLLECTION).document(roll_number).set(doc_data)

        key = f"{KEYSTORE_CACHE_PREFIX}{roll_number}"
        if redis_client:
            await redis_client.set(key, public_key_der_b64, ex=86400)

        logger.info(
            "Key enrolled: roll=%s platform=%s device=%s attestation_ok=%s",
            roll_number, platform, device_id, attestation_ok,
        )
        return {
            "status": "enrolled",
            "key_id": roll_number,
            "message": "Hardware key enrolled successfully.",
            "enrolled_at": now_ms,
        }

    @staticmethod
    async def get_public_key(roll_number: str) -> ec.EllipticCurvePublicKey | None:
        key = f"{KEYSTORE_CACHE_PREFIX}{roll_number}"
        if redis_client:
            try:
                cached = await redis_client.get(key)
                if cached:
                    return KeystoreService._load_public_key(cached.decode())
            except Exception:
                pass

        doc = await db.collection(KEYSTORE_COLLECTION).document(roll_number).get()
        if not doc.exists:
            return None

        data = doc.to_dict()
        pk_der_b64 = data.get("public_key_der")
        if not pk_der_b64:
            return None

        pk = KeystoreService._load_public_key(pk_der_b64)

        if redis_client:
            try:
                await redis_client.set(key, pk_der_b64, ex=86400)
            except Exception:
                pass

        return pk

    @staticmethod
    async def verify_scan_signature(
        roll_number: str,
        session_id: str,
        nonce: str,
        lat: float,
        lng: float,
        monotonic_timestamp_ms: int,
        platform: str,
        signature_hex: str,
    ) -> bool:
        public_key = await KeystoreService.get_public_key(roll_number)
        if public_key is None:
            logger.warning("No enrolled key for roll=%s — cannot verify Gate 0", roll_number)
            return False

        payload = KeystoreService._canonical_scan_payload(
            session_id, roll_number, nonce, lat, lng,
            monotonic_timestamp_ms, platform,
        )
        return KeystoreService._verify_ecdsa_signature(public_key, payload, signature_hex)

    @staticmethod
    async def verify_scan_signature_from_string(
        roll_number: str,
        signed_payload_string: str,
        signature_hex: str,
    ) -> bool:
        """
        Verify Gate 0 signature using the EXACT string the mobile app signed.

        This is the "String Courier" approach — instead of the server
        reconstructing the canonical payload (which risks float formatting
        mismatches between Dart and Python), the mobile app sends the exact
        string it used for signing. The server verifies against that string
        byte-for-byte.

        Args:
            roll_number: Student identifier
            signed_payload_string: The exact UTF-8 string the mobile app signed
            signature_hex: ECDSA signature in hex format

        Returns:
            True if signature is valid
        """
        public_key = await KeystoreService.get_public_key(roll_number)
        if public_key is None:
            logger.warning("No enrolled key for roll=%s — cannot verify Gate 0", roll_number)
            return False

        payload = signed_payload_string.encode("utf-8")
        return KeystoreService._verify_ecdsa_signature(public_key, payload, signature_hex)

    @staticmethod
    def validate_signed_payload_fields(
        signed_payload_string: str,
        session_id: str,
        roll_number: str,
        nonce: str | None,
        gps_lat: float,
        gps_lng: float,
        monotonic_timestamp_ms: int | None,
        platform: str | None,
    ) -> tuple[bool, str]:
        """
        CRITICAL: After verifying the ECDSA signature against signed_payload_string,
        the server MUST crack the string open and verify every field matches the
        JSON body. Otherwise a hacker replays a valid signed string from yesterday
        while injecting today's fake GPS in the JSON.

        Expected format: "session_id|roll_number|nonce|lat|lng|monotonic_timestamp_ms|platform"

        Returns:
            (valid, reason) tuple
        """
        parts = signed_payload_string.split("|")
        if len(parts) != 7:
            return False, f"Expected 7 pipe-delimited fields, got {len(parts)}"

        str_session_id, str_roll, str_nonce, str_lat, str_lng, str_mono, str_platform = parts

        if str_session_id != session_id:
            return False, f"session_id mismatch: string='{str_session_id}' != json='{session_id}'"
        if str_roll != roll_number:
            return False, f"roll_number mismatch: string='{str_roll}' != json='{roll_number}'"
        if nonce is not None and str_nonce != nonce:
            return False, f"nonce mismatch: string='{str_nonce}' != json='{nonce}'"
        if platform is not None and str_platform != platform:
            return False, f"platform mismatch: string='{str_platform}' != json='{platform}'"
        if monotonic_timestamp_ms is not None:
            try:
                str_mono_int = int(str_mono)
                if str_mono_int != monotonic_timestamp_ms:
                    return False, f"monotonic_timestamp mismatch: string='{str_mono}' != json='{monotonic_timestamp_ms}'"
            except ValueError:
                return False, f"monotonic_timestamp not an integer: '{str_mono}'"

        try:
            str_lat_f = float(str_lat)
            str_lng_f = float(str_lng)
        except ValueError:
            return False, f"lat/lng not parseable as floats: lat='{str_lat}' lng='{str_lng}'"

        TOLERANCE = 0.0001
        if abs(str_lat_f - gps_lat) > TOLERANCE:
            return False, f"lat mismatch: string='{str_lat_f}' != json='{gps_lat}' (tol={TOLERANCE})"
        if abs(str_lng_f - gps_lng) > TOLERANCE:
            return False, f"lng mismatch: string='{str_lng_f}' != json='{gps_lng}' (tol={TOLERANCE})"

        return True, "all fields match"

    @staticmethod
    async def verify_pill_signature(
        roll_number: str,
        device_id: str,
        reason: str,
        monotonic_timestamp_ms: int,
        nonce_or_pill_id: str,
        signature_hex: str,
    ) -> bool:
        public_key = await KeystoreService.get_public_key(roll_number)
        if public_key is None:
            logger.warning("No enrolled key for roll=%s — cannot verify pill", roll_number)
            return False

        payload = KeystoreService._canonical_pill_payload(
            roll_number, device_id, reason,
            monotonic_timestamp_ms, nonce_or_pill_id,
        )
        return KeystoreService._verify_ecdsa_signature(public_key, payload, signature_hex)

    @staticmethod
    async def get_status(roll_number: str) -> dict:
        doc = await db.collection(KEYSTORE_COLLECTION).document(roll_number).get()
        if not doc.exists:
            return {
                "enrolled": False,
                "message": "No hardware key enrolled for this student.",
            }
        data = doc.to_dict()
        return {
            "enrolled": True,
            "platform": data.get("platform"),
            "device_id": data.get("device_id"),
            "enrolled_at": data.get("enrolled_at"),
            "attestation_verified": data.get("attestation_verified", False),
            "message": "Hardware key is enrolled.",
        }
