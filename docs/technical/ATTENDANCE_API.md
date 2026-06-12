# Attendance API — Single Source of Truth

There are two student attendance endpoints. Use the table below to choose:

| Endpoint | Use Case | Auth |
|----------|----------|------|
| `POST /api/v1/attendance/submit` | **Primary** — full trust engine (HMAC QR + GPS + device binding + rate limited) | JWT, student role |
| `POST /api/v1/student/mark-attendance` | **Alternative** — reactive trust stream, lighter validation | Firebase ID token, student role |

All other attendance write paths are device-specific or admin-only (see below).

---

## Primary Endpoint: `POST /api/v1/attendance/submit`

**Auth:** JWT Bearer (student role, RBAC enforced)  
**Rate Limit:** 1 request per 10 seconds per student

### Request

```json
{
  "student_id": "string",
  "session_id": "string",
  "qr_payload": "string",
  "qr_signature": "string",
  "gps_latitude": 0.0,
  "gps_longitude": 0.0,
  "gps_accuracy": 1.0,
  "device_fingerprint": "string",
  "timestamp": 0,
  "integrity_token": "string | null",
  "integrity_nonce": "string | null",
  "is_offline": false,
  "biometric_verified": false
}
```

### Response

**200 Success:**
```json
{
  "success": true,
  "message": "Attendance recorded successfully",
  "attendance_id": "string",
  "status": "present | already_present | rejected | pending_audit",
  "trust_score": 85,
  "flags": ["GPS_NEAR_EDGE"]
}
```

| Status | Meaning |
|--------|---------|
| `present` | Accepted — attendance recorded |
| `already_present` | Duplicate — already marked for this session |
| `rejected` | Rejected — one or more trust gates failed |
| `pending_audit` | Flagged — evidence stored for admin review |

**Error Responses:**
- `403 Forbidden` — Identity mismatch or account BLOCKED
- `409 Conflict` — Request with same `integrity_nonce` already processed
- `429 Too Many Requests` — Rate limited (>1 request in 10s)
- `422 Unprocessable` — Invalid QR format or missing required fields

---

## Alternative Endpoint: `POST /api/v1/student/mark-attendance`

**Auth:** Firebase ID Token (student role)  
**Rate Limit:** Not enforced at this endpoint

### Request

```json
{
  "session_id": "string",
  "qr_token": "string",
  "location_data": {
    "gps": { "lat": 0.0, "lng": 0.0, "acc": 0.0 }
  },
  "device_info": { ... },
  "is_offline": false
}
```

Note: `student_id` is resolved from the Firebase ID token, not sent by the client.

---

## Other Attendance Endpoints

| Endpoint | Used By | Purpose |
|----------|---------|---------|
| `POST /api/v1/student/attendance/verify` | Student app (alt) | Protocol v6.0 QR verification with 7-second time window |
| `POST /api/v1/board/session/attendance/record-live` | SmartBoard | RFID/NFC-based live attendance recording |
| `POST /api/v1/sync/submit` | Offline sync | Batch submission of offline-scanned records (202 Accepted) |
| `GET /api/v1/attendance/status/{session_id}` | Student app | Check if attendance was already committed (for 429 recovery) |

---

## Trust Engine Gates

| Gate | Check | Pass Condition | Fail Reason |
|------|-------|---------------|-------------|
| Gate 0 (Identity) | student_id matches JWT | `submission.student_id == current_user.id` | `IDENTITY_MISMATCH` |
| Gate 1 (Nonce) | Replay protection | `integrity_nonce` not seen before (Redis check) | `NONCE_REUSED` |
| Gate 1b (Status) | Account not BLOCKED | Firestore user status != BLOCKED | `ACCOUNT_BLOCKED` |
| Gate 2 (Crypto) | HMAC-SHA256 QR token | Token age < 3.5s, valid HMAC against Redis-stored seed | `INVALID_QR`, `TOKEN_EXPIRED` |
| Gate 3 (Integrity) | Play Integrity token | Valid token (Android only, fail-open) | `INTEGRITY_FAILED` |
| Gate 4 (Spatial) | GPS geofence | Distance from session center < radius (default 50m) | `GPS_OUT_OF_BOUNDS` |
| Gate 5 (Device) | Fingerprint match | `device_fingerprint` matches device registered in Redis roster | `DEVICE_UNREGISTERED` |

**Trust Score:** Base 100, deducts:
- `GPS_NEAR_EDGE`: -10
- `MONOTONIC_DRIFT`: -20
- Offline scan: capped at 69 → forced `pending_audit`

---

## Session Detection (mobile-side)

The mobile app detects active sessions via:

1. **PRIMARY: Firestore snapshot listener** on `ActiveSessions` where `section_id == student.section_id` and `status == 'ACTIVE'`
   - Zero server cost
   - Instant updates

2. **FALLBACK: `GET /api/v1/student/active-session`**
   - Uses section_id from JWT (0 Firestore reads for identity)
   - Single indexed query on ActiveSessions → 1 read

---

## Required Fields Per Scan

| Field | Required | Purpose |
|-------|----------|---------|
| `student_id` | ✅ | Identity binding |
| `session_id` | ✅ | Session context (resolved from QR in alt flow) |
| `qr_payload` | ✅ | QR token from SmartBoard display (Gate 2) |
| `qr_signature` | ✅ | HMAC hex signature for crypto verification |
| `device_fingerprint` | ✅ | Device binding (Gate 5) |
| `gps_latitude` / `gps_longitude` | ✅ | Geofence check (Gate 4) |
| `gps_accuracy` | ✅ | Location quality |
| `timestamp` | ✅ | TOTP age check (Gate 2) |
| `integrity_nonce` | Recommended | Replay protection (prevents double-processing) |
