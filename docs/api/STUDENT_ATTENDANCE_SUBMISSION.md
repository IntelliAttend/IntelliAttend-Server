# Student Attendance Submission — Server Contract (v6.2+)

> **⚠️ API CONSOLIDATION (May 2026):** All student attendance scans now flow through a single endpoint.
> Legacy routes `POST /api/v1/student/mark-attendance` and `POST /api/v1/student/attendance/verify`
> have been **deleted**. The old `/api/v1/sync/student` returns `410 Gone`.
> See [V2 Attendance API](#2-endpoint) below.

## Overview

The SmartBoard generates a rotating QR code. The student scans it using their mobile app. The student's phone then sends the QR payload **along with GPS coordinates, device fingerprint, hardware signature, and timestamp** to the server. The server validates everything — ECDSA hardware proof, cryptographic integrity, device binding, spatial proximity — and responds with the attendance verdict.

---

## Architecture: Zero-Latency Geofence & Client-Side Pre-Filtering (The "Bouncer")

This system uses the **Timeline Pre-Warming Approach** combined with static surveyed classroom coordinates.

### How it works

1. **SmartBoards are stationary** — their GPS coordinates are surveyed once and stored in the `rooms` or `classrooms` Firestore collection.
2. **At session ignition** — the server flattens the room's coordinates into the `ActiveSessions/{session_id}` document under a `geofence` sub-object.
3. **The student phone listens to Firestore** — the moment `ActiveSessions` status changes to `"active"`, the app receives the document via snapshot listener.
4. **The phone runs the math instantly** — no additional API call needed. The app compares the student's GPS against the geofence using `Geolocator.distanceBetween()`.
5. **The Bouncer blocks** — if the student is outside the geofence radius, the app refuses to render the scanner UI. No API request is ever made.

### Firestore ActiveSession Document (with geofence)

```json
{
  "session_id": "abc123def456",
  "status": "active",
  "classroom_id": "room-101",
  "section_id": "CSE-A",
  "subject_id": "CS501",
  "subject_name": "Data Structures",
  "faculty_name": "Dr. Smith",
  "geofence": {
    "lat": 17.5567,
    "lng": 78.5620,
    "radius_meters": 40
  },
  "ignited_at": <Timestamp>,
  "present_count": 0,
  "expected_count": 60,
  ...
}
```

### Scenario A: The Dorm Room Cheater

- T−3 min: Phone pre-warms GPS. Student is in the hostel (800m away).
- T=0: Firestore snapshot fires — `status: "active"`, `geofence: {lat, lng, radius: 40}`.
- App math: `distanceBetween(hostel, classroom) = 800m > 40m`
- **Result:** Scanner UI is blocked. Red screen: *"You are 800m away. Move to Room 101."*
- **No API call is made.**

### Scenario B: The Honest Student

- T−3 min: Phone pre-warms GPS. Student is inside the academic block.
- T=0: Firestore snapshot fires — `status: "active"`, `geofence: {lat, lng, radius: 40}`.
- App math: `distanceBetween(student, classroom) = 5m < 40m`
- **Result:** Scanner UI activates. GPS shifts to `LocationAccuracy.best` for precise submission.

### ⚠️ Security Immutable Rule: The Blind Server

**The server is the ultimate judge. The client-side Bouncer is a UX optimization, NOT a security control.**

A compromised device can bypass the local UI block and force a POST to `/api/v1/student/attendance/verify`. The server **always** runs its own Haversine distance check against the coordinates in Redis/TLS cache. If the server math fails, the response is `403 TRUST_REJECTED`, overriding any client-side pass.

### Where the geofence data comes from

The server resolves coordinates at ignition time from the following sources (in order):

| Priority | Collection | Field Names | Created By |
|---|---|---|---|
| 1 (preferred) | `rooms` | `latitude`, `longitude`, `gps_tolerance_meters` | `InfrastructureService.provision_room()` |
| 2 (fallback) | `rooms` | `location.latitude`, `location.longitude` | `AdminService.register_room_complete()` |
| 3 (legacy) | `classrooms` | `latitude`, `longitude`, `gps_override_radius` | Timetable seeding |

The default radius is 40 meters if no room document has a configured value.

---

---

## 1. The Complete Data Flow

```
┌─────────────────────┐
│     SmartBoard       │  Generates QR: "session_id|timestamp_ms|nonce|HMAC"
│  (owns session_secret)│  (TOTP-style, rotates every ~5s)
└────────┬────────────┘
         │ Student scans QR with phone camera
         ▼
┌─────────────────────┐
│   Student Phone      │  Sends HTTP POST to server with:
│  (captures QR + GPS) │    - qr_payload + qr_signature (from QR)
│                      │    - gps_latitude, gps_longitude, gps_accuracy
│                      │    - device_fingerprint
│                      │    - session_id, student_id, timestamp
└────────┬────────────┘
│ POST /api/v2/attendance/scan
          ▼
┌─────────────────────────────────────────────────┐
│                    SERVER                         │
│                                                   │
│  Gate 0 (Keystore):  ECDSA signature verification │
│  Gate 1 (Crypto):    HMAC TOTP + 15s drift win   │
│  Gate 2 (Hardware):  Device FP + root + monotonic│
│  Gate 3 (Spatial):   Haversine GPS geofence      │
│                                                   │
│  On verdict:                                      │
│    ACCEPT       → PRESENT (Firestore + Websocket)  │
│    PENDING_AUDIT→ PendingAudit collection         │
│    REJECT       → 4xx with error_code             │
└─────────────────────────────────────────────────┘
```

---

## 2. Endpoint

```
POST /api/v2/attendance/scan
Authorization: Bearer <Firebase_ID_Token>
Content-Type: application/json
X-App-Version: <MAJOR.MINOR.PATCH>  (required for Gate 0 enforcement)
```

**Auth requirements:**
- Firebase ID token in `Authorization` header (JWT)
- User must have role `student`
- `student_id` resolves from JWT if omitted from body

**Offline sync:**
```
POST /api/v2/attendance/sync
Authorization: Bearer <Firebase_ID_Token>
Content-Type: application/json

{ "scans": [ { ... }, { ... } ] }  // 1–50 offline scans
```
Each scan in the batch runs through the exact same `StudentScanService.process_scan()` four-gate trust engine.
No separate validation logic. No bypass.

---

## 3. Request Payload

```json
{
  "session_id": "abc123def456",
  "student_id": "23n31a6645@mrcet.ac.in",

  "qr_token": "1715318400|a8f5b9c2d4e6f1a2b3c4d5e6f7a8b9c0",

  "gps_lat": 17.385044,
  "gps_lng": 78.486671,
  "gps_accuracy": 4.2,

  "device_fingerprint": "a1b2c3d4e5f6a7b8c9d0e1f2",
  "is_mocked": false,

  "signature": "3046022100...",
  "signed_payload_string": "abc123def456|23n31a6645@mrcet.ac.in|nonce123|17.385044|78.486671|1234567890123|android",
  "nonce": "nonce123",
  "platform": "android",
  "monotonic_timestamp_ms": 1234567890123,
  "reboot_seq": 3,

  "is_rooted": false,
  "was_offline": false
}
```

### Field Reference

| Field | Type | Required | Description |
|---|---|---|---|
| `session_id` | string | **yes** | Active session ID |
| `student_id` | string | no | Roll number or email. Falls back to JWT if omitted. |
| `qr_token` | string | **yes** | Signed timestamp: `unix_seconds\|HMAC-SHA256(session_secret, unix_seconds)` |
| `gps_lat` | float | **yes** | Phone GPS latitude |
| `gps_lng` | float | **yes** | Phone GPS longitude |
| `gps_accuracy` | float | no | GPS accuracy in meters |
| `device_fingerprint` | string | **yes** | Hardware-derived device fingerprint |
| `is_mocked` | bool | no | True if device detects GPS mocking (default: false) |
| `signature` | string | see note | ECDSA signature (hex, DER) over `signed_payload_string`. **Required for app ≥ 2.0.0** |
| `signed_payload_string` | string | see note | Exact UTF-8 string the hardware key signed: `session_id\|roll_number\|nonce\|lat\|lng\|monotonic_timestamp_ms\|platform` |
| `nonce` | string | see note | Cryptographic nonce used in the canonical payload |
| `platform` | string | no | `android` or `ios` — determines monotonic clock tolerance |
| `monotonic_timestamp_ms` | int | see note | Device monotonic clock (ms). `elapsedRealtime()` on Android, `mach_absolute_time()` on iOS |
| `reboot_seq` | int | see note | Device reboot counter (≥1) |
| `is_rooted` | bool | no | True if device reports rooted/jailbroken status. Hard REJECT. |
| `was_offline` | bool | no | True if scan was captured offline. Triggers score cap (max 69) + `PENDING_AUDIT` |

**Note on Gate 0 (Hardware Signature):** App versions ≥ 2.0.0 **MUST** provide `signature` + `signed_payload_string` + `nonce`. Pre-2.0.0 clients are allowed through with a deprecation warning.

**Note on monotonic fields:** `monotonic_timestamp_ms`, `reboot_seq`, and `platform` must all be present together if monotonic verification is enabled.

---

## 4. How QR Codes Work (Math Behind the Scan)

### 4.1 SmartBoard Generates the QR

The SmartBoard continuously generates QR codes using a **split-knowledge secret**:

```
half1 = server_generated_random (stored in Redis at session ignition)
half2 = HMAC-SHA256(board_hardware_id, half1).hexdigest()[:16]
full_secret = half1 + half2    ← only the SmartBoard ever knows the full secret
```

The QR content is a **signed timestamp** (TOTP-style):
```
unix_seconds|HMAC-SHA256(full_secret, str(unix_seconds))[:16]
```

The **HMAC signature is truncated to the first 16 hex characters**.

### 4.2 Server Validates the QR (Gate 1 — `TOTPValidator`)

The server (inside `StudentScanService.process_scan()`):
1. Reads the session's `half1` and `hardware_id` from Redis (O(1) HSET lookup)
2. Reconstructs the same `full_secret`
3. Splits the `qr_token` on `|`, recomputes the HMAC over the timestamp
4. Checks the timestamp is within a **15-second age window** (configurable)

If the HMAC doesn't match → `QR_EXPIRED`

---

## 5. Server Validation Pipeline (Four Gates)

| Gate | What is checked | If it fails |
|---|---|---|
| **Gate 0** (Keystore) | ECDSA signature over `signed_payload_string` matches enrolled public key | `SIG_INVALID` / `SIGNATURE_REQUIRED` |
| | Signed payload fields match JSON body (`validate_signed_payload_fields`) | `SIG_INVALID` |
| **Gate 1** (Crypto) | HMAC TOTP matches + timestamp within 15s window | `QR_EXPIRED` |
| **Gate 2** (Hardware) | Device not rooted, GPS not mocked, fingerprint matches registered device, monotonic clock drift within tolerance | `DEVICE_ROOTED` / `DEVICE_MOCKED` / `DEVICE_MISMATCH` / `MONOTONIC_DRIFT` |
| **Gate 3** (Spatial) | Haversine distance to classroom ≤ geofence radius | `LOCATION_OUTSIDE_GEOFENCE` |

### Trust Engine Scoring

| Signal | Max Points | Condition |
|---|---|---|
| QR valid | 50 | Gate 1 passes |
| GPS inner zone | 40 | Distance < 15m from classroom |
| GPS buffer zone | 24 | Distance 15-40m (60% points) |
| GPS outer zone | 0 | Distance > 40m |

If `was_offline=True`, score is **capped at 69** (below both ACCEPT=90 and FLAG=70) → forced to `PENDING_AUDIT`.

**Verdict thresholds (Zero-Trust hardened):**
- Score >= 90 → **ACCEPT** (status: PRESENT)
- Score >= 70 → **FLAG** (status: SUSPICIOUS)
- Score < 70 → **REJECT** (403 error)

Rationale: QR alone (50 pts) is below the FLAG threshold (70 pts), ensuring that a remote student cannot achieve SUSPICIOUS via QR alone. A student must be inside the buffer zone (24 pts) to even reach FLAG, and must be in the inner zone (40 pts) to reach ACCEPT.

### ⚠️ Hard Vetoes (override score-based verdict)

The following conditions trigger an **immediate REJECT** regardless of total trust score. These are checked in Step 7 before the score comparison:

| Condition | Trigger | Response |
|---|---|---|
| `GPS_OUT_OF_BOUNDS` | Haversine distance > geofence radius | `403 TRUST_REJECTED` |
| `GPS_OUTSIDE_CAMPUS` | GPS outside campus polygon boundary | `403 TRUST_REJECTED` |
| `MISSING_GPS` | No GPS data in payload | `403 TRUST_REJECTED` |
| `DEVICE_ROOTED` | `is_rooted: true` or Play Integrity root detection | `403 TRUST_REJECTED` |
| `FAIL_INTEGRITY_CHECK` | Play Integrity `should_block: true` | `403 TRUST_REJECTED` |

These hard vetoes mean that even if a student has a perfect QR (50 pts), being outside the geofence (0 GPS pts) produces `GPS_OUT_OF_BOUNDS` → immediate REJECT, never reaching the score comparison.

---

## 6. Server Response

### 6.1 Success (present / already_present / pending_audit)

**Status code:** 200

```json
{
  "status": "present",
  "student_id": "23n31a6645@mrcet.ac.in",
  "trust_score": 90,
  "flags": [],
  "message": "Attendance recorded"
}
```

**Status code:** 200 (already marked)

```json
{
  "status": "already_present",
  "student_id": "23n31a6645@mrcet.ac.in",
  "trust_score": 90,
  "flags": [],
  "message": "Already marked present for this session"
}
```

**Status code:** 200 (offline — pending audit)

```json
{
  "status": "pending_audit",
  "student_id": "23n31a6645@mrcet.ac.in",
  "trust_score": 69,
  "flags": ["OFFLINE_SCAN"],
  "message": "Scan recorded offline. Will be audited when connectivity is restored."
}
```

### 6.2 Possible Flags

| Flag | Meaning |
|---|---|
| `GPS_NEAR_EDGE` | Student is in the outer half of the geofence radius |
| `GPS_OUT_OF_BOUNDS` | GPS beyond 40m from classroom → 0 GPS points |
| `GPS_OUTSIDE_CAMPUS` | GPS outside the campus polygon boundary |
| `LOW_GPS_ACCURACY` | GPS accuracy > 50m |
| `NO_BIOMETRIC` | `biometric_verified` was false |
| `MISSING_GPS` | No GPS data submitted |
| `LATE_MARKING` | Scanned > 10 minutes after session start |
| `ATTESTATION_BYPASSED` | Play Integrity/safety net attestation was unavailable |
| `CALIBRATION_MODE` | Session is in calibration mode (accepts all) |
| `FAIL_INTEGRITY_CHECK` | Device integrity check failed |
| `DEVICE_ROOTED` | Device reported as rooted/jailbroken |
| `INTEGRITY_NONCE_MISMATCH` | Integrity nonce does not match |

### 6.3 Error Responses

**4xx — Rejected (with error_code)**
```json
{
  "status": "rejected",
  "student_id": "23n31a6645@mrcet.ac.in",
  "trust_score": 0,
  "flags": [],
  "message": "Hardware signature does not match enrolled key"
}
```

**Common error_code values:**
| Code | Gate | Meaning |
|---|---|---|
| `SIGNATURE_REQUIRED` | Gate 0 | App ≥ 2.0.0 must provide ECDSA signature |
| `SIG_INVALID` | Gate 0 | Hardware signature doesn't match enrolled key |
| `KEY_NOT_ENROLLED` | Gate 0 | Student hasn't enrolled a hardware key |
| `SESSION_NOT_FOUND` | Gate 1 | Session ID not in Redis |
| `SESSION_INCOMPLETE` | Gate 1 | Session missing cryptographic key material |
| `QR_EXPIRED` | Gate 1 | HMAC mismatch or QR older than 15s |
| `RATE_LIMITED` | Gate 2 | Too many scan attempts |
| `DEVICE_ROOTED` | Gate 2 | Device is rooted/jailbroken |
| `DEVICE_MOCKED` | Gate 2 | GPS mocking detected |
| `DEVICE_UNREGISTERED` | Gate 2 | No registered device for this student |
| `DEVICE_MISMATCH` | Gate 2 | Fingerprint doesn't match registered device |
| `MONOTONIC_DRIFT` | Gate 2 | Clock drift exceeds tolerance |
| `LOCATION_OUTSIDE_GEOFENCE` | Gate 3 | GPS distance exceeds geofence radius |
| `SERVICE_UNAVAILABLE` | — | Redis unavailable |

---

## 7. Authentication Details

### 7.1 Firebase ID Token

The mobile app must send a valid Firebase Authentication ID token:

```
Authorization: Bearer <firebase_id_token>
```

The server:
1. Verifies the token with Firebase Admin SDK
2. Resolves the user profile from Firestore
3. Checks the user role is `student`
4. Verifies the request `student_id` matches the authenticated user's email
5. Checks device binding (user's `device_id` in Firestore must match `device_fingerprint`)

**Important:** The `X-Device-ID` header is NOT required for this endpoint (device binding is checked via body field `device_fingerprint` vs Firestore profile).

### 7.2 Idempotency Key (Optional)

Include this header to make retries safe:

```
Idempotency-Key: 550e8400-e29b-41d4-a716-446655440000
```

When provided:
- If the request succeeds, the server caches the response. A retry with the same key returns the cached response.
- If the request is already being processed, the server returns 409 RETRY_LATER.
- The key is scoped to the authenticated user (not global), so guessing another student's key doesn't work.

---

## 8. How the Phone Gets the session_id

Before scanning, the phone must know the active `session_id`. There are two parallel mechanisms:

### 8.1 Firestore Snapshot Listener (Primary — Recommended)

The phone listens to Firestore:

```
ActiveSessions (collection)
  └── document: <session_id>
       ├── status: "active"
       ├── section_id: <student's section>
       ├── room_id: <classroom>
       └── ...
```

Query: `ActiveSessions.where("section_id", "==", my_section).where("status", "==", "active")`

### 8.2 REST Fallback

```
GET /api/v1/student/active-session
Authorization: Bearer <token>
```

Returns:
```json
{
  "session": {
    "session_id": "abc123",
    "subject_id": "CS501",
    "section_id": "CSE-A",
    "room_id": "room-101",
    "faculty_id": "faculty@mrcet.ac.in",
    "status": "active"
  },
  "message": "Active session found."
}
```

---

## 9. Offline Scans

Offline scans ARE supported via `POST /api/v2/attendance/sync`. When the student is offline:

1. The phone captures the QR and GPS normally.
2. Since the QR's 15-second window will expire, the phone saves the full scan payload locally.
3. When connectivity returns, the phone sends a batch (1–50 scans) to `/api/v2/attendance/sync`.
4. Each scan is fed through the exact same `StudentScanService.process_scan()` four-gate engine with `was_offline=True`.
5. Because the QR has expired, the scan will be **capped at score 69** and placed into `PENDING_AUDIT` status.
6. An hourly audit job re-verifies the ECDSA signature + monotonic math. If both pass, the scan is promoted to PRESENT.

**Key constraint:** The phone must have been online at least once since enrollment to establish the monotonic anchor + keystore enrollment. Truly fresh-out-of-box devices cannot scan offline.

---

## 10. Response-to-UI Mapping (for Mobile Team)

| Response Status | What the Phone Shows |
|---|---|
| `status: "present"` | Green checkmark. "Attendance Marked" |
| `status: "already_present"` | Green silently. "Already marked." |
| `status: "pending_audit"` | Amber clock icon. "Offline scan queued for audit" |
| `status: "rejected"` + `message` field | Red X. Show the error message verbatim |
| `error_code: "QR_EXPIRED"` | "QR expired. Scan the board again." |
| `error_code: "SESSION_NOT_FOUND"` | "Session not found. Refresh and try again." |
| `error_code: "DEVICE_MISMATCH"` | Red error. "Device mismatch. Contact faculty." |
| `error_code: "RATE_LIMITED"` | "Slow down. Wait a few seconds." |
| `error_code: "LOCATION_OUTSIDE_GEOFENCE"` | "You are outside the classroom." |

---

## 11. Important Implementation Notes

1. **QR payload is NOT encrypted.** It is HMAC-signed. Anyone can read the content; they cannot forge it.

2. **GPS must be accurate.** The server uses haversine distance. If the phone reports GPS accuracy > 50m, the GPS score drops to 0. Ensure GPS is warm before scanning (use FusedLocationProvider with 5s warmup).

3. **Clock sync matters.** The QR timestamp is compared against the server's clock. If the phone's clock is off by more than ~12s, valid QR codes from the board will be rejected. Use NTP sync or the server time endpoint:
   ```
   GET /api/v1/time
   → {"status": "success", "timestamp": 1715318400123}
   ```

4. **Device fingerprint stability.** The `device_fingerprint` must remain stable across app reinstalls on the same physical device. Use Android `Settings.Secure.ANDROID_ID` or similar hardware-bound identifier.

5. **QR format for new builds.** Use the decomposed format (`qr_payload` + `qr_signature`), not the legacy `scanned_token`. The server can reconstruct the token internally.

6. **Biometric verification (UX-only).** Set `biometric_verified: true` if the student authenticated via fingerprint/face before/during the scan. This removes the `NO_BIOMETRIC` flag. However, **this boolean carries ZERO trust score weight** — a client can trivially forge `"biometric_verified": true`. The real device integrity signal is the `integrity_token` (Play Integrity / hardware-backed Keystore attestation), which is the only biometric signal the Trust Engine uses for scoring.

7. **No server-side QR generation.** The SmartBoard generates QR codes locally using the shared secret. The server never generates QR tokens for students to scan.
