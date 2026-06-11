# Attendance API — Single Source of Truth

**There is exactly one endpoint for online attendance marking. No fallback, no backup, no backfill.**

```
POST /api/v2/attendance/scan
```

All other attendance write paths were either:
- **Deleted** — `POST /api/v1/student/attendance/verify` (no auth, removed)
- **SmartBoard-only** — `POST /api/v1/board/session/attendance/record-live` (RFID/NFC, different physical device)
- **Faculty-only** — `POST /api/v1/faculty/manual-mark` and `/attendance/offline-sync` (admin override)

The mobile app must **only** use `POST /api/v2/attendance/scan`. Period.

---

## The Only Attendance Endpoint

### `POST /api/v2/attendance/scan`

**Auth:** JWT Bearer (student role)  
**Rate Limit:** 3 requests per 10 seconds per student

### Request

```json
{
  "student_id": "string (required)",
  "session_id": "string (optional — resolved from QR if absent)",
  "qr_payload": "string (required — raw base64 from QR or v7.0 token)",
  "qr_signature": "string (optional — HMAC hex signature for v6.x)",
  "gps_latitude": 0.0,
  "gps_longitude": 0.0,
  "gps_accuracy": 0.0,
  "device_fingerprint": "string (required)",
  "timestamp": 0,
  "is_offline": false,
  "monotonic_timestamp": "int (optional)",
  "reboot_seq": "int (optional)",
  "platform": "string (optional — 'android' | 'ios')",
  "crypto_signature": "string (optional — ECDSA base64/hex)",
  "keystore_public_key": "string (optional — DER base64)",
  "nonce": "string (default '')",
  "biometric_verified": false,
  "client_request_id": "string (default '' — for idempotency)",
  "signed_payload_string": "string (optional)",
  "is_v7": false,
  "t3_lat": 0.0,
  "t3_lng": 0.0,
  "t3_acc": 0.0,
  "anchor_step_count": "int (optional)",
  "pedometer_delta": "int (optional)",
  "t3_timestamp_ms": "int (optional)",
  "shadow_trail": [{"lat": 0.0, "lng": 0.0, "accuracy": 0.0, "timestamp_ms": 0}]
}
```

### Response

**200 Success:**
```json
{
  "status": "present | already_present | rejected | pending_audit",
  "student_id": "string",
  "trust_score": 85,
  "flags": ["GPS_NEAR_EDGE"],
  "message": "Attendance marked successfully"
}
```

| Status | Meaning |
|--------|---------|
| `present` | Accepted — attendance recorded |
| `already_present` | Duplicate — already marked for this session |
| `rejected` | Rejected — one or more trust gates failed |
| `pending_audit` | Flagged — evidence stored for admin review |

**Error Responses:**
- `409 Conflict` — Request with same `client_request_id` already in progress
- `429 Too Many Requests` — Rate limited (>3 scans in 10s)
- `422 Unprocessable` — Invalid QR format or missing required fields
- `401 Unauthorized` — Invalid/missing JWT

---

## Trust Engine Gates (what determines pass/fail)

| Gate | Check | Pass Condition | Fail Reason |
|------|-------|---------------|-------------|
| Gate 0 (Keystore) | ECDSA signature | Valid `crypto_signature` matching enrolled public key | `INVALID_SIGNATURE`, `KEY_NOT_ENROLLED` |
| Gate 1 (Crypto/TOTP) | QR token HMAC-SHA256 | Token age < 15s, valid HMAC | `INVALID_QR`, `TOKEN_EXPIRED` |
| Gate 2 (Hardware) | Device fingerprint match | `device_fingerprint` matches registered device, not rooted/mocked | `DEVICE_COMPROMISED` |
| Gate 3 (Spatial) | GPS geofence | Distance from session center < radius (default 50m) | `GPS_OUT_OF_BOUNDS` |
| Gate 3.5 (T-3) | Anchor stillness | T-3 GPS matches current GPS within threshold | Suspected relay attack |

**Trust Score:** Base 100, deducts:
- `GPS_NEAR_EDGE`: -10
- `MONOTONIC_DRIFT`: -20
- Offline scan: capped at 69 → forced `pending_audit`

---

## Session Detection Flow (mobile-side)

The mobile app detects active sessions via:

1. **PRIMARY: Firestore snapshot listener** on `sessions` where `section_id == student.section_id` and `status == 'active'`
   - Zero server cost
   - Instant updates

2. **FALLBACK: `GET /api/v1/student/active-session`**
   - 1 Firestore read per call
   - Use when snapshot listener fails

---

## Required Fields Per Scan

| Field | Required | Purpose |
|-------|----------|---------|
| `student_id` | ✅ | Identity |
| `qr_payload` | ✅ | QR token from SmartBoard display |
| `device_fingerprint` | ✅ | Device binding (Gate 2) |
| `gps_latitude` / `gps_longitude` | ✅ | Geofence check (Gate 3) |
| `gps_accuracy` | ✅ | Location quality |
| `timestamp` | ✅ | TOTP age check (Gate 1) |
| `client_request_id` | Recommended | Idempotency (prevents double-processing) |

---

## What Was Removed

`POST /api/v1/student/attendance/verify` — **Deleted.** This endpoint had a complete 8-step pipeline but **zero authentication**. Any unauthenticated caller could mark attendance for any student. It was removed in commit `delete-unauthenticated-endpoint`. Do not use it, do not rely on it, it does not exist.
