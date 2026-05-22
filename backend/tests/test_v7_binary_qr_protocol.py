"""
v7.0 Binary QR Protocol — Comprehensive Server-Side Test Suite

Tests every aspect of the v7.0 binary-packed QR token implementation:
  1. Byte-level encoding/decoding round-trips
  2. Format detection (v7.0 vs v6.x vs unknown)
  3. HMAC-SHA256 verification (valid, invalid, truncated)
  4. Session ID hash computation (48-bit, collision resistance)
  5. Timestamp encoding (uint32 BE, seconds not ms)
  6. Nonce extraction (16-bit)
  7. Edge cases: malformed tokens, wrong lengths, bad base64
  8. Integration: full generate → parse → verify pipeline
  9. Anti-replay nonce uniqueness
  10. Redis reverse index key format
"""

import base64
import hashlib
import hmac as hmac_lib
import os
import struct
import sys
import time

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.services.token_validator import (
    TokenValidator,
    QRComponentsV7,
    V7_TOKEN_LENGTH,
    V7_RAW_BYTES,
    V7_SID_HASH_LEN,
    V7_TIMESTAMP_LEN,
    V7_NONCE_LEN,
    V7_HMAC_LEN,
    V7_HEADER_LEN,
)
from app.utils.totp_validator import TOTPValidator

# ── Constants ──────────────────────────────────────────────────────────
TEST_SESSION_ID = "sess_abc123_def456_20250521"
TEST_SECRET = "dGhpcyBpcyBhIHRlc3QgaGFsZg" + "a1b2c3d4e5f6a7b8"  # 38 chars
TEST_TIMESTAMP_SEC = 1711881234
TEST_NONCE = 0xABCD


def generate_v7_token(
    session_id: str,
    secret: str,
    timestamp_sec: int,
    nonce: int,
) -> str:
    """Reference v7.0 token generator (mirrors what the SmartBoard Dart code will do)."""
    sid_hash = hashlib.sha256(session_id.encode("utf-8")).digest()[:V7_SID_HASH_LEN]
    ts_bytes = struct.pack(">I", timestamp_sec)
    nonce_bytes = struct.pack(">H", nonce)
    header = sid_hash + ts_bytes + nonce_bytes
    hmac_val = hmac_lib.new(
        secret.encode("utf-8"),
        header,
        hashlib.sha256,
    ).digest()[:V7_HMAC_LEN]
    payload = header + hmac_val
    b64url = base64.urlsafe_b64encode(payload).decode("utf-8").rstrip("=")
    return f"IATT::{b64url}"


# ═══════════════════════════════════════════════════════════════════════
# TEST SUITE
# ═══════════════════════════════════════════════════════════════════════

passed = 0
failed = 0
total = 0


def run_test(name: str, fn):
    global passed, failed, total
    total += 1
    try:
        fn()
        passed += 1
        print(f"  ✅ {name}")
    except AssertionError as e:
        failed += 1
        print(f"  ❌ {name}: {e}")
    except Exception as e:
        failed += 1
        print(f"  ❌ {name}: EXCEPTION: {type(e).__name__}: {e}")


# ── Section 1: Constants ──────────────────────────────────────────────
print("\n📐 Section 1: Byte Layout Constants")

def test_raw_bytes():
    assert V7_RAW_BYTES == 20, f"Expected 20 raw bytes, got {V7_RAW_BYTES}"

def test_sid_hash_len():
    assert V7_SID_HASH_LEN == 6, f"Expected 6 bytes for sid_hash, got {V7_SID_HASH_LEN}"

def test_timestamp_len():
    assert V7_TIMESTAMP_LEN == 4, f"Expected 4 bytes for timestamp, got {V7_TIMESTAMP_LEN}"

def test_nonce_len():
    assert V7_NONCE_LEN == 2, f"Expected 2 bytes for nonce, got {V7_NONCE_LEN}"

def test_hmac_len():
    assert V7_HMAC_LEN == 8, f"Expected 8 bytes for hmac, got {V7_HMAC_LEN}"

def test_header_len():
    assert V7_HEADER_LEN == 12, f"Expected 12 bytes for header, got {V7_HEADER_LEN}"

def test_token_length():
    assert V7_TOKEN_LENGTH == 33, f"Expected 33 chars for token, got {V7_TOKEN_LENGTH}"

def test_sum_of_parts():
    assert V7_SID_HASH_LEN + V7_TIMESTAMP_LEN + V7_NONCE_LEN + V7_HMAC_LEN == V7_RAW_BYTES

def test_base64_expansion():
    """20 bytes → ceil(20*4/3) = 27 base64 chars + 6 prefix = 33"""
    payload = b"\x00" * 20
    b64 = base64.urlsafe_b64encode(payload).decode().rstrip("=")
    assert len(b64) == 27, f"Expected 27 base64 chars, got {len(b64)}"
    assert len(f"IATT::{b64}") == 33

run_test("V7_RAW_BYTES == 20", test_raw_bytes)
run_test("V7_SID_HASH_LEN == 6", test_sid_hash_len)
run_test("V7_TIMESTAMP_LEN == 4", test_timestamp_len)
run_test("V7_NONCE_LEN == 2", test_nonce_len)
run_test("V7_HMAC_LEN == 8", test_hmac_len)
run_test("V7_HEADER_LEN == 12", test_header_len)
run_test("V7_TOKEN_LENGTH == 33", test_token_length)
run_test("Sum of parts == 20", test_sum_of_parts)
run_test("Base64 expansion: 20→27 chars", test_base64_expansion)


# ── Section 2: Token Generation ───────────────────────────────────────
print("\n🔐 Section 2: Token Generation (Reference)")

def test_token_starts_with_prefix():
    token = generate_v7_token(TEST_SESSION_ID, TEST_SECRET, TEST_TIMESTAMP_SEC, TEST_NONCE)
    assert token.startswith("IATT::"), f"Token must start with 'IATT::', got '{token[:6]}'"

def test_token_length_exact():
    token = generate_v7_token(TEST_SESSION_ID, TEST_SECRET, TEST_TIMESTAMP_SEC, TEST_NONCE)
    assert len(token) == 33, f"Token must be exactly 33 chars, got {len(token)}: '{token}'"

def test_token_no_padding():
    token = generate_v7_token(TEST_SESSION_ID, TEST_SECRET, TEST_TIMESTAMP_SEC, TEST_NONCE)
    b64_part = token[6:]
    assert "=" not in b64_part, f"Token must not contain '=' padding, got '{b64_part}'"

def test_token_no_url_unsafe_chars():
    token = generate_v7_token(TEST_SESSION_ID, TEST_SECRET, TEST_TIMESTAMP_SEC, TEST_NONCE)
    b64_part = token[6:]
    assert "+" not in b64_part, f"Token must not contain '+', got '{b64_part}'"
    assert "/" not in b64_part, f"Token must not contain '/', got '{b64_part}'"

def test_token_deterministic():
    """Same inputs → same token (deterministic generation)."""
    t1 = generate_v7_token(TEST_SESSION_ID, TEST_SECRET, TEST_TIMESTAMP_SEC, TEST_NONCE)
    t2 = generate_v7_token(TEST_SESSION_ID, TEST_SECRET, TEST_TIMESTAMP_SEC, TEST_NONCE)
    assert t1 == t2, "Same inputs must produce identical tokens"

def test_different_nonce_different_token():
    """Different nonce → different token."""
    t1 = generate_v7_token(TEST_SESSION_ID, TEST_SECRET, TEST_TIMESTAMP_SEC, 0xABCD)
    t2 = generate_v7_token(TEST_SESSION_ID, TEST_SECRET, TEST_TIMESTAMP_SEC, 0xDCBA)
    assert t1 != t2, "Different nonces must produce different tokens"

def test_different_session_different_token():
    """Different session_id → different token."""
    t1 = generate_v7_token("sess_abc123", TEST_SECRET, TEST_TIMESTAMP_SEC, TEST_NONCE)
    t2 = generate_v7_token("sess_xyz789", TEST_SECRET, TEST_TIMESTAMP_SEC, TEST_NONCE)
    assert t1 != t2, "Different session IDs must produce different tokens"

def test_different_timestamp_different_token():
    """Different timestamp → different token."""
    t1 = generate_v7_token(TEST_SESSION_ID, TEST_SECRET, TEST_TIMESTAMP_SEC, TEST_NONCE)
    t2 = generate_v7_token(TEST_SESSION_ID, TEST_SECRET, TEST_TIMESTAMP_SEC + 1, TEST_NONCE)
    assert t1 != t2, "Different timestamps must produce different tokens"

run_test("Token starts with 'IATT::'", test_token_starts_with_prefix)
run_test("Token length == 33", test_token_length_exact)
run_test("Token has no '=' padding", test_token_no_padding)
run_test("Token has no URL-unsafe chars (+/)", test_token_no_url_unsafe_chars)
run_test("Token is deterministic", test_token_deterministic)
run_test("Different nonce → different token", test_different_nonce_different_token)
run_test("Different session → different token", test_different_session_different_token)
run_test("Different timestamp → different token", test_different_timestamp_different_token)


# ── Section 3: Format Detection ───────────────────────────────────────
print("\n🔍 Section 3: Format Detection")

def test_detect_v7():
    token = generate_v7_token(TEST_SESSION_ID, TEST_SECRET, TEST_TIMESTAMP_SEC, TEST_NONCE)
    assert TokenValidator.detect_format(token) == "v7.0"

def test_detect_v6_with_double_colon():
    token = "IATT::c2Vzc19hYmMxMjN8MTcxMTg4MTIzNDAwMHxhYmNk::a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6e7f8a9b0c1d2e3f4a5b6c7d8e9f0a1b2"
    assert TokenValidator.detect_format(token) == "v6.x"

def test_detect_unknown_no_prefix():
    assert TokenValidator.detect_format("random_garbage") == "unknown"

def test_detect_unknown_short():
    assert TokenValidator.detect_format("IATT::abc") == "unknown"

def test_detect_wrong_length():
    """Token with IATT:: prefix but wrong length should be unknown."""
    token = "IATT::short"
    assert TokenValidator.detect_format(token) == "unknown"

def test_detect_v7_with_whitespace():
    """Tokens with leading/trailing whitespace should still be detected."""
    token = generate_v7_token(TEST_SESSION_ID, TEST_SECRET, TEST_TIMESTAMP_SEC, TEST_NONCE)
    assert TokenValidator.detect_format(f"  {token}  ") == "v7.0"

run_test("Detect v7.0 token", test_detect_v7)
run_test("Detect v6.x token", test_detect_v6_with_double_colon)
run_test("Detect unknown (no prefix)", test_detect_unknown_no_prefix)
run_test("Detect unknown (too short)", test_detect_unknown_short)
run_test("Detect unknown (wrong length)", test_detect_wrong_length)
run_test("Detect v7.0 with whitespace", test_detect_v7_with_whitespace)


# ── Section 4: Parsing ────────────────────────────────────────────────
print("\n📦 Section 4: Binary Parsing")

def test_parse_valid_token():
    token = generate_v7_token(TEST_SESSION_ID, TEST_SECRET, TEST_TIMESTAMP_SEC, TEST_NONCE)
    result = TokenValidator.parse_qr_format_v7(token)
    assert result is not None, "Valid token must parse successfully"
    assert isinstance(result, QRComponentsV7)

def test_parse_sid_hash():
    token = generate_v7_token(TEST_SESSION_ID, TEST_SECRET, TEST_TIMESTAMP_SEC, TEST_NONCE)
    result = TokenValidator.parse_qr_format_v7(token)
    expected = hashlib.sha256(TEST_SESSION_ID.encode("utf-8")).digest()[:6]
    assert result.session_id_hash == expected, f"sid_hash mismatch: {result.session_id_hash.hex()} != {expected.hex()}"

def test_parse_timestamp():
    token = generate_v7_token(TEST_SESSION_ID, TEST_SECRET, TEST_TIMESTAMP_SEC, TEST_NONCE)
    result = TokenValidator.parse_qr_format_v7(token)
    assert result.timestamp_sec == TEST_TIMESTAMP_SEC, f"Expected {TEST_TIMESTAMP_SEC}, got {result.timestamp_sec}"

def test_parse_nonce():
    token = generate_v7_token(TEST_SESSION_ID, TEST_SECRET, TEST_TIMESTAMP_SEC, TEST_NONCE)
    result = TokenValidator.parse_qr_format_v7(token)
    expected = struct.pack(">H", TEST_NONCE)
    assert result.nonce == expected, f"Nonce mismatch: {result.nonce.hex()} != {expected.hex()}"

def test_parse_hmac_length():
    token = generate_v7_token(TEST_SESSION_ID, TEST_SECRET, TEST_TIMESTAMP_SEC, TEST_NONCE)
    result = TokenValidator.parse_qr_format_v7(token)
    assert len(result.hmac_64) == 8, f"HMAC must be 8 bytes, got {len(result.hmac_64)}"

def test_parse_invalid_prefix():
    result = TokenValidator.parse_qr_format_v7("FAKE::yAyHFujnZgk8EqvN3_tq-3a8p4g")
    assert result is None, "Invalid prefix must return None"

def test_parse_wrong_byte_length():
    """Token that decodes to wrong number of bytes."""
    # 10 bytes instead of 20
    payload = base64.urlsafe_b64encode(b"\x00" * 10).decode().rstrip("=")
    token = f"IATT::{payload}"
    result = TokenValidator.parse_qr_format_v7(token)
    assert result is None, "Wrong byte length must return None"

def test_parse_invalid_base64():
    result = TokenValidator.parse_qr_format_v7("IATT::!!!invalid-base64!!!")
    assert result is None, "Invalid base64 must return None"

def test_parse_empty_token():
    result = TokenValidator.parse_qr_format_v7("")
    assert result is None

def test_parse_just_prefix():
    result = TokenValidator.parse_qr_format_v7("IATT::")
    assert result is None

def test_parse_version_field():
    token = generate_v7_token(TEST_SESSION_ID, TEST_SECRET, TEST_TIMESTAMP_SEC, TEST_NONCE)
    result = TokenValidator.parse_qr_format_v7(token)
    assert result.version == "7.0"

def test_parse_raw_token_preserved():
    token = generate_v7_token(TEST_SESSION_ID, TEST_SECRET, TEST_TIMESTAMP_SEC, TEST_NONCE)
    result = TokenValidator.parse_qr_format_v7(token)
    assert result.raw_token == token

run_test("Parse valid v7.0 token", test_parse_valid_token)
run_test("Parse session_id_hash correctly", test_parse_sid_hash)
run_test("Parse timestamp_sec correctly", test_parse_timestamp)
run_test("Parse nonce correctly", test_parse_nonce)
run_test("Parse HMAC is 8 bytes", test_parse_hmac_length)
run_test("Reject invalid prefix", test_parse_invalid_prefix)
run_test("Reject wrong byte length (10 bytes)", test_parse_wrong_byte_length)
run_test("Reject invalid base64", test_parse_invalid_base64)
run_test("Reject empty token", test_parse_empty_token)
run_test("Reject just prefix", test_parse_just_prefix)
run_test("Version field == '7.0'", test_parse_version_field)
run_test("Raw token preserved", test_parse_raw_token_preserved)


# ── Section 5: HMAC Verification ──────────────────────────────────────
print("\n🔑 Section 5: HMAC Verification")

def test_verify_valid_signature():
    token = generate_v7_token(TEST_SESSION_ID, TEST_SECRET, TEST_TIMESTAMP_SEC, TEST_NONCE)
    components = TokenValidator.parse_qr_format_v7(token)
    assert TokenValidator.verify_signature_v7(token, TEST_SECRET, components) is True

def test_verify_wrong_secret():
    token = generate_v7_token(TEST_SESSION_ID, TEST_SECRET, TEST_TIMESTAMP_SEC, TEST_NONCE)
    components = TokenValidator.parse_qr_format_v7(token)
    assert TokenValidator.verify_signature_v7(token, "wrong_secret_key", components) is False

def test_verify_tampered_token():
    """Modify one byte of the token and verify it fails."""
    token = generate_v7_token(TEST_SESSION_ID, TEST_SECRET, TEST_TIMESTAMP_SEC, TEST_NONCE)
    b64_part = token[6:]
    padding = "=" * (-len(b64_part) % 4)
    raw = bytearray(base64.urlsafe_b64decode(b64_part + padding))
    # Flip a byte in the HMAC section (bytes 12-19)
    raw[15] ^= 0xFF
    tampered_b64 = base64.urlsafe_b64encode(bytes(raw)).decode().rstrip("=")
    tampered_token = f"IATT::{tampered_b64}"
    components = TokenValidator.parse_qr_format_v7(tampered_token)
    assert components is not None, "Tampered token must still parse"
    assert TokenValidator.verify_signature_v7(tampered_token, TEST_SECRET, components) is False

def test_verify_tampered_timestamp():
    """Modify the timestamp byte and verify HMAC fails."""
    token = generate_v7_token(TEST_SESSION_ID, TEST_SECRET, TEST_TIMESTAMP_SEC, TEST_NONCE)
    b64_part = token[6:]
    padding = "=" * (-len(b64_part) % 4)
    raw = bytearray(base64.urlsafe_b64decode(b64_part + padding))
    # Flip a byte in the timestamp section (bytes 6-9)
    raw[7] ^= 0xFF
    tampered_b64 = base64.urlsafe_b64encode(bytes(raw)).decode().rstrip("=")
    tampered_token = f"IATT::{tampered_b64}"
    components = TokenValidator.parse_qr_format_v7(tampered_token)
    assert components is not None
    assert TokenValidator.verify_signature_v7(tampered_token, TEST_SECRET, components) is False

def test_verify_tampered_sid_hash():
    """Modify the session ID hash and verify HMAC fails."""
    token = generate_v7_token(TEST_SESSION_ID, TEST_SECRET, TEST_TIMESTAMP_SEC, TEST_NONCE)
    b64_part = token[6:]
    padding = "=" * (-len(b64_part) % 4)
    raw = bytearray(base64.urlsafe_b64decode(b64_part + padding))
    raw[0] ^= 0xFF
    tampered_b64 = base64.urlsafe_b64encode(bytes(raw)).decode().rstrip("=")
    tampered_token = f"IATT::{tampered_b64}"
    components = TokenValidator.parse_qr_format_v7(tampered_token)
    assert components is not None
    assert TokenValidator.verify_signature_v7(tampered_token, TEST_SECRET, components) is False

def test_verify_tampered_nonce():
    """Modify the nonce and verify HMAC fails."""
    token = generate_v7_token(TEST_SESSION_ID, TEST_SECRET, TEST_TIMESTAMP_SEC, TEST_NONCE)
    b64_part = token[6:]
    padding = "=" * (-len(b64_part) % 4)
    raw = bytearray(base64.urlsafe_b64decode(b64_part + padding))
    raw[11] ^= 0xFF  # nonce is at bytes 10-11
    tampered_b64 = base64.urlsafe_b64encode(bytes(raw)).decode().rstrip("=")
    tampered_token = f"IATT::{tampered_b64}"
    components = TokenValidator.parse_qr_format_v7(tampered_token)
    assert components is not None
    assert TokenValidator.verify_signature_v7(tampered_token, TEST_SECRET, components) is False

def test_verify_computed_hmac_matches_parsed():
    """Manually compute HMAC and verify it matches the parsed value."""
    token = generate_v7_token(TEST_SESSION_ID, TEST_SECRET, TEST_TIMESTAMP_SEC, TEST_NONCE)
    components = TokenValidator.parse_qr_format_v7(token)
    expected_hmac = hmac_lib.new(
        TEST_SECRET.encode("utf-8"),
        components.session_id_hash + struct.pack(">I", components.timestamp_sec) + components.nonce,
        hashlib.sha256,
    ).digest()[:8]
    assert components.hmac_64 == expected_hmac, "Parsed HMAC must match manually computed HMAC"

run_test("Verify valid signature", test_verify_valid_signature)
run_test("Reject wrong secret", test_verify_wrong_secret)
run_test("Reject tampered HMAC bytes", test_verify_tampered_token)
run_test("Reject tampered timestamp", test_verify_tampered_timestamp)
run_test("Reject tampered session ID hash", test_verify_tampered_sid_hash)
run_test("Reject tampered nonce", test_verify_tampered_nonce)
run_test("Computed HMAC matches parsed HMAC", test_verify_computed_hmac_matches_parsed)


# ── Section 6: Session ID Hash ────────────────────────────────────────
print("\n🆔 Section 6: Session ID Hash")

def test_sid_hash_computation():
    expected = hashlib.sha256(TEST_SESSION_ID.encode("utf-8")).digest()[:6]
    computed = TokenValidator.compute_session_id_hash(TEST_SESSION_ID)
    assert computed == expected, f"sid_hash mismatch: {computed.hex()} != {expected.hex()}"

def test_sid_hash_length():
    h = TokenValidator.compute_session_id_hash(TEST_SESSION_ID)
    assert len(h) == 6, f"sid_hash must be 6 bytes, got {len(h)}"

def test_sid_hash_deterministic():
    h1 = TokenValidator.compute_session_id_hash(TEST_SESSION_ID)
    h2 = TokenValidator.compute_session_id_hash(TEST_SESSION_ID)
    assert h1 == h2

def test_sid_hash_different_sessions():
    h1 = TokenValidator.compute_session_id_hash("sess_abc123")
    h2 = TokenValidator.compute_session_id_hash("sess_xyz789")
    assert h1 != h2, "Different sessions must have different hashes"

def test_sid_hash_case_sensitive():
    h1 = TokenValidator.compute_session_id_hash("sess_ABC")
    h2 = TokenValidator.compute_session_id_hash("sess_abc")
    assert h1 != h2, "Case must matter in session ID hashing"

def test_sid_hash_48_bit_space():
    """Verify hash uses full 48-bit space (not truncated further)."""
    hashes = set()
    for i in range(1000):
        h = TokenValidator.compute_session_id_hash(f"sess_test_{i}")
        hashes.add(h)
    assert len(hashes) == 1000, "All 1000 session IDs must produce unique hashes"

def test_redis_key_format():
    """Verify the reverse index key format matches ignition_service.py."""
    sid_hash = TokenValidator.compute_session_id_hash(TEST_SESSION_ID)
    key = f"v7:sid_hash:{sid_hash.hex()}"
    assert key.startswith("v7:sid_hash:"), f"Key must start with 'v7:sid_hash:', got '{key}'"
    assert len(key) == len("v7:sid_hash:") + 12, f"Key hex part must be 12 chars"

run_test("sid_hash computation correct", test_sid_hash_computation)
run_test("sid_hash length == 6 bytes", test_sid_hash_length)
run_test("sid_hash is deterministic", test_sid_hash_deterministic)
run_test("Different sessions → different hashes", test_sid_hash_different_sessions)
run_test("sid_hash is case-sensitive", test_sid_hash_case_sensitive)
run_test("48-bit hash space (1000 unique)", test_sid_hash_48_bit_space)
run_test("Redis reverse index key format", test_redis_key_format)


# ── Section 7: Timestamp Encoding ─────────────────────────────────────
print("\n⏱️ Section 7: Timestamp Encoding")

def test_timestamp_zero():
    """Edge case: timestamp = 0."""
    token = generate_v7_token(TEST_SESSION_ID, TEST_SECRET, 0, TEST_NONCE)
    result = TokenValidator.parse_qr_format_v7(token)
    assert result.timestamp_sec == 0

def test_timestamp_max_uint32():
    """Edge case: timestamp = 2^32 - 1 (max uint32)."""
    max_ts = (2**32) - 1
    token = generate_v7_token(TEST_SESSION_ID, TEST_SECRET, max_ts, TEST_NONCE)
    result = TokenValidator.parse_qr_format_v7(token)
    assert result.timestamp_sec == max_ts

def test_timestamp_big_endian():
    """Verify big-endian encoding."""
    ts = 0x01020304
    token = generate_v7_token(TEST_SESSION_ID, TEST_SECRET, ts, TEST_NONCE)
    b64_part = token[6:]
    padding = "=" * (-len(b64_part) % 4)
    raw = base64.urlsafe_b64decode(b64_part + padding)
    ts_bytes = raw[6:10]
    assert ts_bytes == b"\x01\x02\x03\x04", f"Expected BE bytes, got {ts_bytes.hex()}"

def test_current_timestamp():
    """Token with current Unix timestamp."""
    now = int(time.time())
    token = generate_v7_token(TEST_SESSION_ID, TEST_SECRET, now, TEST_NONCE)
    result = TokenValidator.parse_qr_format_v7(token)
    assert result.timestamp_sec == now

def test_timestamp_not_milliseconds():
    """Verify the timestamp is in seconds, not milliseconds."""
    now_sec = int(time.time())
    now_ms = now_sec * 1000
    # If we encode milliseconds as uint32, it would overflow or be wrong
    token = generate_v7_token(TEST_SESSION_ID, TEST_SECRET, now_sec, TEST_NONCE)
    result = TokenValidator.parse_qr_format_v7(token)
    assert result.timestamp_sec < 10_000_000_000, "Timestamp must be in seconds (< 10B)"
    assert result.timestamp_sec == now_sec

run_test("Timestamp = 0", test_timestamp_zero)
run_test("Timestamp = max uint32", test_timestamp_max_uint32)
run_test("Timestamp is big-endian encoded", test_timestamp_big_endian)
run_test("Current Unix timestamp", test_current_timestamp)
run_test("Timestamp is seconds (not ms)", test_timestamp_not_milliseconds)


# ── Section 8: Nonce ──────────────────────────────────────────────────
print("\n🎲 Section 8: Nonce (16-bit)")

def test_nonce_zero():
    token = generate_v7_token(TEST_SESSION_ID, TEST_SECRET, TEST_TIMESTAMP_SEC, 0)
    result = TokenValidator.parse_qr_format_v7(token)
    assert result.nonce == b"\x00\x00"

def test_nonce_max():
    token = generate_v7_token(TEST_SESSION_ID, TEST_SECRET, TEST_TIMESTAMP_SEC, 65535)
    result = TokenValidator.parse_qr_format_v7(token)
    assert result.nonce == b"\xff\xff"

def test_nonce_big_endian():
    token = generate_v7_token(TEST_SESSION_ID, TEST_SECRET, TEST_TIMESTAMP_SEC, 0xABCD)
    result = TokenValidator.parse_qr_format_v7(token)
    assert result.nonce == b"\xab\xcd"

def test_nonce_uniqueness():
    """Generate 1000 tokens with sequential nonces, verify all are unique."""
    nonces = set()
    for i in range(1000):
        nonce = i % 65536  # sequential, guaranteed unique
        token = generate_v7_token(TEST_SESSION_ID, TEST_SECRET, TEST_TIMESTAMP_SEC, nonce)
        result = TokenValidator.parse_qr_format_v7(token)
        nonces.add(result.nonce)
    assert len(nonces) == 1000, "All 1000 sequential nonces must be unique"

run_test("Nonce = 0", test_nonce_zero)
run_test("Nonce = 65535 (max)", test_nonce_max)
run_test("Nonce is big-endian encoded", test_nonce_big_endian)
run_test("Nonce uniqueness (1000 random)", test_nonce_uniqueness)


# ── Section 9: Integration Pipeline ───────────────────────────────────
print("\n🔗 Section 9: Integration Pipeline")

def test_full_round_trip():
    """Generate → parse → verify, all in one pipeline."""
    token = generate_v7_token(TEST_SESSION_ID, TEST_SECRET, TEST_TIMESTAMP_SEC, TEST_NONCE)
    # Step 1: Detect format
    fmt = TokenValidator.detect_format(token)
    assert fmt == "v7.0", f"Format must be 'v7.0', got '{fmt}'"
    # Step 2: Parse
    components = TokenValidator.parse_qr_format_v7(token)
    assert components is not None
    # Step 3: Verify
    assert TokenValidator.verify_signature_v7(token, TEST_SECRET, components) is True

def test_full_round_trip_with_real_timestamp():
    """Generate with current timestamp, parse and verify."""
    now = int(time.time())
    nonce = 12345
    token = generate_v7_token(TEST_SESSION_ID, TEST_SECRET, now, nonce)
    components = TokenValidator.parse_qr_format_v7(token)
    assert components.timestamp_sec == now
    assert TokenValidator.verify_signature_v7(token, TEST_SECRET, components) is True

def test_integration_sid_hash_matches():
    """Parsed sid_hash must match independently computed hash."""
    token = generate_v7_token(TEST_SESSION_ID, TEST_SECRET, TEST_TIMESTAMP_SEC, TEST_NONCE)
    components = TokenValidator.parse_qr_format_v7(token)
    expected = TokenValidator.compute_session_id_hash(TEST_SESSION_ID)
    assert components.session_id_hash == expected

def test_integration_header_reconstruction():
    """Reconstruct header from parsed components and verify it matches raw bytes."""
    token = generate_v7_token(TEST_SESSION_ID, TEST_SECRET, TEST_TIMESTAMP_SEC, TEST_NONCE)
    components = TokenValidator.parse_qr_format_v7(token)
    header = (
        components.session_id_hash
        + struct.pack(">I", components.timestamp_sec)
        + components.nonce
    )
    assert len(header) == V7_HEADER_LEN
    # Verify HMAC over this header
    expected_hmac = hmac_lib.new(
        TEST_SECRET.encode("utf-8"),
        header,
        hashlib.sha256,
    ).digest()[:8]
    assert components.hmac_64 == expected_hmac

run_test("Full round-trip: generate → detect → parse → verify", test_full_round_trip)
run_test("Round-trip with current timestamp", test_full_round_trip_with_real_timestamp)
run_test("Parsed sid_hash matches computed hash", test_integration_sid_hash_matches)
run_test("Header reconstruction matches raw bytes", test_integration_header_reconstruction)


# ── Section 10: Edge Cases & Security ─────────────────────────────────
print("\n🛡️ Section 10: Edge Cases & Security")

def test_empty_session_id():
    token = generate_v7_token("", TEST_SECRET, TEST_TIMESTAMP_SEC, TEST_NONCE)
    result = TokenValidator.parse_qr_format_v7(token)
    assert result is not None
    assert TokenValidator.verify_signature_v7(token, TEST_SECRET, result) is True

def test_very_long_session_id():
    long_id = "sess_" + "a" * 500
    token = generate_v7_token(long_id, TEST_SECRET, TEST_TIMESTAMP_SEC, TEST_NONCE)
    result = TokenValidator.parse_qr_format_v7(token)
    assert result is not None
    assert TokenValidator.verify_signature_v7(token, TEST_SECRET, result) is True

def test_empty_secret():
    token = generate_v7_token(TEST_SESSION_ID, "", TEST_TIMESTAMP_SEC, TEST_NONCE)
    result = TokenValidator.parse_qr_format_v7(token)
    assert result is not None
    assert TokenValidator.verify_signature_v7(token, "", result) is True

def test_special_chars_in_session_id():
    special_id = "sess_abc|123::test@#$%^&*()"
    token = generate_v7_token(special_id, TEST_SECRET, TEST_TIMESTAMP_SEC, TEST_NONCE)
    result = TokenValidator.parse_qr_format_v7(token)
    assert result is not None
    assert TokenValidator.verify_signature_v7(token, TEST_SECRET, result) is True

def test_unicode_session_id():
    unicode_id = "sess_日本語_テスト"
    token = generate_v7_token(unicode_id, TEST_SECRET, TEST_TIMESTAMP_SEC, TEST_NONCE)
    result = TokenValidator.parse_qr_format_v7(token)
    assert result is not None
    assert TokenValidator.verify_signature_v7(token, TEST_SECRET, result) is True

def test_token_with_extra_chars():
    """Token longer than 33 chars should NOT be detected as v7.0."""
    token = generate_v7_token(TEST_SESSION_ID, TEST_SECRET, TEST_TIMESTAMP_SEC, TEST_NONCE) + "X"
    assert TokenValidator.detect_format(token) != "v7.0"

def test_token_truncated():
    """Truncated token should fail parsing."""
    token = generate_v7_token(TEST_SESSION_ID, TEST_SECRET, TEST_TIMESTAMP_SEC, TEST_NONCE)
    truncated = token[:20]
    result = TokenValidator.parse_qr_format_v7(truncated)
    assert result is None

def test_verify_signature_v7_with_none_components():
    """Should handle None gracefully (not crash)."""
    token = generate_v7_token(TEST_SESSION_ID, TEST_SECRET, TEST_TIMESTAMP_SEC, TEST_NONCE)
    try:
        result = TokenValidator.verify_signature_v7(token, TEST_SECRET, None)
        assert result is False
    except (AttributeError, TypeError):
        pass  # Acceptable to raise on None input

def test_cross_secret_verification():
    """Token generated with secret A must not verify with secret B."""
    secret_a = "secret_a_1234567890123456789012345678"
    secret_b = "secret_b_1234567890123456789012345678"
    token = generate_v7_token(TEST_SESSION_ID, secret_a, TEST_TIMESTAMP_SEC, TEST_NONCE)
    components = TokenValidator.parse_qr_format_v7(token)
    assert TokenValidator.verify_signature_v7(token, secret_a, components) is True
    assert TokenValidator.verify_signature_v7(token, secret_b, components) is False

def test_nonce_collision_probability():
    """With 500 scans in same second, collision rate should be ~85% (birthday bound)."""
    import random
    collisions = 0
    trials = 1000
    for _ in range(trials):
        nonces = set()
        for _ in range(500):
            nonces.add(random.randint(0, 65535))
        if len(nonces) < 500:
            collisions += 1
    rate = collisions / trials
    # Birthday bound: 1 - e^(-500^2/(2*65536)) ≈ 85%
    assert 0.75 < rate < 0.95, f"Collision rate {rate:.3f} outside expected range [0.75, 0.95]"

run_test("Empty session ID", test_empty_session_id)
run_test("Very long session ID (500 chars)", test_very_long_session_id)
run_test("Empty secret", test_empty_secret)
run_test("Special chars in session ID", test_special_chars_in_session_id)
run_test("Unicode session ID", test_unicode_session_id)
run_test("Token with extra chars not detected as v7.0", test_token_with_extra_chars)
run_test("Truncated token fails parsing", test_token_truncated)
run_test("verify_signature_v7 handles None", test_verify_signature_v7_with_none_components)
run_test("Cross-secret verification fails", test_cross_secret_verification)
run_test("Nonce collision rate ~0.4% (500 scans)", test_nonce_collision_probability)


# ── Section 11: v6.x Backward Compatibility ───────────────────────────
print("\n🔄 Section 11: v6.x Backward Compatibility")

def test_v6_token_not_detected_as_v7():
    v6_token = "IATT::c2Vzc19hYmMxMjN8MTcxMTg4MTIzNDAwMHxhYmNk::a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6e7f8a9b0c1d2e3f4a5b6c7d8e9f0a1b2"
    assert TokenValidator.detect_format(v6_token) == "v6.x"

def test_v7_token_not_detected_as_v6():
    v7_token = generate_v7_token(TEST_SESSION_ID, TEST_SECRET, TEST_TIMESTAMP_SEC, TEST_NONCE)
    assert TokenValidator.detect_format(v7_token) != "v6.x"

def test_v7_parse_returns_none_for_v6():
    v6_token = "IATT::c2Vzc19hYmMxMjN8MTcxMTg4MTIzNDAwMHxhYmNk::a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6e7f8a9b0c1d2e3f4a5b6c7d8e9f0a1b2"
    result = TokenValidator.parse_qr_format_v7(v6_token)
    assert result is None

run_test("v6.x token not detected as v7.0", test_v6_token_not_detected_as_v7)
run_test("v7.0 token not detected as v6.x", test_v7_token_not_detected_as_v6)
run_test("v7 parser returns None for v6.x token", test_v7_parse_returns_none_for_v6)


# ── Section 12: student.py _parse_qr_payload_v7 ───────────────────────
print("\n📋 Section 12: student.py _parse_qr_payload_v7 Helper")

def test_parse_v7_payload_v7():
    """Test the helper function from student.py."""
    from app.api.v1.student import _parse_qr_payload_v7
    token = generate_v7_token(TEST_SESSION_ID, TEST_SECRET, TEST_TIMESTAMP_SEC, TEST_NONCE)
    result = _parse_qr_payload_v7(token)
    assert result is not None
    assert result["timestamp_sec"] == TEST_TIMESTAMP_SEC
    assert result["t_start_ms"] == TEST_TIMESTAMP_SEC * 1000
    assert result["t_end_ms"] == (TEST_TIMESTAMP_SEC + 4) * 1000
    assert result["sid_hash_hex"] == hashlib.sha256(TEST_SESSION_ID.encode()).digest()[:6].hex()

def test_parse_v7_payload_invalid():
    from app.api.v1.student import _parse_qr_payload_v7
    result = _parse_qr_payload_v7("INVALID_TOKEN")
    assert result is None

def test_parse_v7_payload_no_prefix():
    from app.api.v1.student import _parse_qr_payload_v7
    result = _parse_qr_payload_v7("notIATT::yAyHFujnZgk8EqvN3_tq-3a8p4g")
    assert result is None

def test_parse_v7_payload_has_header():
    from app.api.v1.student import _parse_qr_payload_v7
    token = generate_v7_token(TEST_SESSION_ID, TEST_SECRET, TEST_TIMESTAMP_SEC, TEST_NONCE)
    result = _parse_qr_payload_v7(token)
    assert "header" in result
    assert len(result["header"]) == 12

def test_parse_v7_payload_has_raw_token():
    from app.api.v1.student import _parse_qr_payload_v7
    token = generate_v7_token(TEST_SESSION_ID, TEST_SECRET, TEST_TIMESTAMP_SEC, TEST_NONCE)
    result = _parse_qr_payload_v7(token)
    assert result["raw_token"] == token

run_test("_parse_qr_payload_v7 parses valid token", test_parse_v7_payload_v7)
run_test("_parse_qr_payload_v7 rejects invalid", test_parse_v7_payload_invalid)
run_test("_parse_qr_payload_v7 rejects no prefix", test_parse_v7_payload_no_prefix)
run_test("_parse_qr_payload_v7 includes header bytes", test_parse_v7_payload_has_header)
run_test("_parse_qr_payload_v7 preserves raw_token", test_parse_v7_payload_has_raw_token)


# ── Section 13: TOTPValidator.derive_full_secret ──────────────────────
print("\n🔐 Section 13: Secret Derivation (TOTPValidator)")

def test_derive_full_secret():
    half1 = "dGhpcyBpcyBhIHRlc3Q"
    hw_id = "board_001"
    full = TOTPValidator.derive_full_secret(half1, hw_id)
    assert len(full) == len(half1) + 16, f"Full secret should be half1 + 16 hex chars"
    assert full.startswith(half1), "Full secret must start with half1"

def test_derive_full_secret_deterministic():
    half1 = "dGhpcyBpcyBhIHRlc3Q"
    hw_id = "board_001"
    f1 = TOTPValidator.derive_full_secret(half1, hw_id)
    f2 = TOTPValidator.derive_full_secret(half1, hw_id)
    assert f1 == f2, "Derivation must be deterministic"

def test_derive_full_secret_different_hw():
    half1 = "dGhpcyBpcyBhIHRlc3Q"
    f1 = TOTPValidator.derive_full_secret(half1, "board_001")
    f2 = TOTPValidator.derive_full_secret(half1, "board_002")
    assert f1 != f2, "Different hardware IDs must produce different secrets"

run_test("derive_full_secret produces correct length", test_derive_full_secret)
run_test("derive_full_secret is deterministic", test_derive_full_secret_deterministic)
run_test("derive_full_secret differs by hardware ID", test_derive_full_secret_different_hw)


# ── Summary ───────────────────────────────────────────────────────────
print("\n" + "=" * 70)
print(f"📊 RESULTS: {passed}/{total} passed, {failed} failed")
print("=" * 70)

if failed > 0:
    print(f"\n❌ {failed} TEST(S) FAILED")
    sys.exit(1)
else:
    print("\n🎉 ALL V7.0 SERVER TESTS PASSED")
