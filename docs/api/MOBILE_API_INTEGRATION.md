# IntelliAttend Mobile API Integration Guide (v2.0)

This document provides the official technical specifications for the mobile app (Android/Kotlin) to communicate with the IntelliAttend Backend.

---

## 1. Server Configuration

| Environment | Base URL | Protocol |
|---|---|---|
| **Development** | `https://api-dev.balaseetharamanjaneyulu.com` | HTTPS (TLS 1.3) |
| **Production** | `https://intelliattend.balaseetharamanjaneyulu.com` | HTTPS |

---

## 2. Authentication & Security

The API supports **two** auth paths. New integrations should use Firebase-first auth.

### Path A — Firebase Auth (Recommended)
1. Client authenticates via **Firebase Auth SDK** (`signInWithEmailAndPassword`).
2. Send the Firebase ID Token to `POST /api/v1/auth/firebase-login`.
3. Server verifies the token via Firebase Admin SDK and returns a **backend JWT**.
4. All subsequent requests use `Authorization: Bearer <backend_jwt>`.

### Path B — Direct Login (Legacy)
1. `POST /api/v1/auth/login` with email + password.
2. Server validates credentials and returns a backend JWT directly.
3. Same backend JWT used for all subsequent requests.

### Headers Required for Authenticated Requests
- `Authorization: Bearer <backend_jwt>`
- `Content-Type: application/json`
- `X-Device-ID: <hardware_id>` (for zero-trust device binding check)

---

## 3. Core API Endpoints

### Health Check
```
GET /health
```

### Authentication (`/api/v1/auth`)

| Method | Path | Description |
|---|---|---|
| `POST` | `/api/v1/auth/login` | Direct login (email + password) |
| `POST` | `/api/v1/auth/firebase-login` | Firebase ID Token exchange |
| `POST` | `/api/v1/auth/logout` | Server-side logout event logging |
| `POST` | `/api/v1/auth/student/register/initiate` | Step 1: Send roll number, receive OTP via email |
| `POST` | `/api/v1/auth/student/register/verify` | Step 2: Verify OTP |
| `POST` | `/api/v1/auth/student/register/complete` | Step 3: Set password + bind hardware |
| `POST` | `/api/v1/auth/firebase-onboard` | Firebase token-based registration |
| `POST` | `/api/v1/auth/forgot-password` | Request password reset PIN |
| `POST` | `/api/v1/auth/verify-otp` | Verify reset PIN |
| `POST` | `/api/v1/auth/reset-password` | Set new password |

### Student (`/api/v1/student`)

| Method | Path | Description |
|---|---|---|
| `POST` | `/api/v1/student/register/initiate` | Registration step 1 (alt path) |
| `POST` | `/api/v1/student/register/verify` | Registration step 2 (alt path) |
| `POST` | `/api/v1/student/register/complete` | Registration step 3 (alt path) |
| `POST` | `/api/v1/student/mark-attendance` | Mark attendance via QR scan |
| `POST` | `/api/v1/student/attendance/verify` | Verify attendance status |
| `POST` | `/api/v1/student/register-device` | Bind device to account |
| `GET` | `/api/v1/student/active-session` | Get current active session |
| `GET` | `/api/v1/student/{student_id}/full-profile` | Get full student profile |
| `GET` | `/api/v1/student/timetable` | Get today's timetable |

### Attendance (`/api/v1/attendance`)

| Method | Path | Description |
|---|---|---|
| `POST` | `/api/v1/attendance/submit` | Submit attendance scan (with trust data) |
| `POST` | `/api/v1/attendance/mock-scan` | Test endpoint (no DB write) |
| `POST` | `/api/v1/attendance/validation-log` | Upload sensor debug data |
| `GET` | `/api/v1/attendance/status/{session_id}` | Check attendance rate-limit status |
| `GET` | `/api/v1/attendance/queue/health` | Commit queue health |
| `GET` | `/api/v1/attendance/queue/dlq` | Dead-letter queue |

### Device Management

| Method | Path | Description |
|---|---|---|
| `POST` | `/api/v1/student/register-device` | Bind phone hardware to account |
| `GET` | `/api/v1/student/active-session` | Check authorized device status |

---

## 4. Attendance Submission (Scan Flow)

```
POST /api/v1/attendance/submit
Authorization: Bearer <backend_jwt>
```

**Payload:**
```json
{
  "session_id": "uuid-from-qr",
  "qr_payload": "signed-jws-token",
  "location": { "lat": 0.0, "lng": 0.0, "accuracy": 1.0 },
  "device_fingerprint": "sha256-hardware-hash"
}
```

---

## 5. Real-Time Communication

For live attendance status updates, connect via WebSocket:

```
wss://intelliattend.balaseetharamanjaneyulu.com/api/v1/websocket/session/{session_id}
wss://api-dev.balaseetharamanjaneyulu.com/api/v1/websocket/session/{session_id}
```

Use Firestore `onSnapshot` listeners for:
- Ghost Class Overrides (`timetable_overrides` collection)
- Live Trust Ring Roster (`ActiveSessions`)
- Class Full Haptic Pulse
- Rogue Device Kill-Switch
- DEFCON Config Tuning
- Faculty Timetable Sync

See `FIRESTORE_LISTENER_SPEC.md` for full details.

---

## 6. Common Error Codes

| Code | Meaning | Mobile Action |
|---|---|---|
| `401` | Token expired / invalid | Redirect to login |
| `403` | Device mismatch | Show "Unauthorized Device" screen |
| `429` | Rate limited | Exponential backoff |
| `422` | Validation error | Check JSON payload |

---

## 7. Debugging & Logs

All responses include `X-Trace-ID`. Include this when reporting issues.

**Validation debug upload:**
```
POST /api/v1/attendance/validation-log
```
Sends local BLE/WiFi sensor data for forensic trust-score analysis.
