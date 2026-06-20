# SmartBoard API — Authentication & Endpoints

## Base URL
```
https://intelliattend.balaseetharamanjaneyulu.com/api/v1/board
```

## Authentication

**Every** API call from the SmartBoard requires:

```
Authorization: Bearer <Firebase ID Token>
```

There are **no** exceptions. No `X-Board-ID` header, no `X-Device-ID`, no device fingerprint, no custom tokens.

### How the Board Gets Its Token

Each SmartBoard has a Firebase Auth account provisioned during registration:

| Field | Example |
|-------|---------|
| Email | `iasb-4208@smartboard.intelliattend.com` |
| Password | Set during provisioning (stored securely on the board) |

**Step 1 — Sign in once at boot (or when token expires):**

```
POST https://identitytoolkit.googleapis.com/v1/accounts:signInWithPassword?key=AIzaSy...
Content-Type: application/json

{
  "email": "iasb-4208@smartboard.intelliattend.com",
  "password": "the-board-password",
  "returnSecureToken": true
}
```

**Response:**
```json
{
  "idToken": "eyJhbGciOiJSUzI1NiIsInR5cCI6IkpXVCJ9...",
  "expiresIn": "3600",
  "refreshToken": "..."
}
```

**Step 2 — Use `idToken` in all API calls:**

```
Authorization: Bearer eyJhbGciOiJSUzI1NiIsInR5cCI6IkpXVCJ9...
```

**Step 3 — Refresh before expiry (1 hour):**

```
POST https://securetoken.googleapis.com/v1/token?key=AIzaSy...
Content-Type: application/json

{
  "grant_type": "refresh_token",
  "refreshToken": "<refreshToken from sign-in>"
}
```

**Response:**
```json
{
  "access_token": "new-id-token...",
  "expires_in": "3600"
}
```

> **Important:** Never hardcode the API key (`AIzaSy...`). Fetch it from the server or bundle it in the app (it's a public key, not a secret). The password must be stored securely (keychain / encrypted storage).

---

## Endpoints

### 1. Activate Session (OTP Entry)

```
POST /api/v1/board/session/initiate
```

**Headers:**
| Header | Value |
|--------|-------|
| `Authorization` | `Bearer <Firebase ID Token>` |
| `Content-Type` | `application/json` |

**Body:**
```json
{
  "otp": "371571"
}
```

**Response `200 OK`:**
```json
{
  "session_id": "33dca24bda7fc8202202",
  "session_secret_half1": "a1b2c3d4...",
  "classroom_id": "room_4208",
  "section_id": "CSE-AIML-A_2025",
  "subject_id": "R22A6951",
  "slot_id": "SLOT_CSE-AIML-A_2025_Friday_P1",
  "faculty_id": "fac03@mrcet.ac.in",
  "expires_at": "2026-05-12T18:07:00Z",
  "ttl_seconds": 7200
}
```

The board then derives the full session secret locally:
```
session_secret = half1 + HMAC-SHA256(board_id, half1)
```

**Error Responses:**
| Code | Error | Meaning |
|------|-------|---------|
| 401 | `OTP_INVALID_OR_EXPIRED` | OTP not found in Redis — ask faculty to restart |
| 401 | `SESSION_EXPIRED` | Session payload expired — ask faculty to restart |
| 401 | `OTP_MISMATCH` | OTP doesn't match stored value — ask faculty to restart |
| 401 | `MISSING_BOARD_ID` | Firebase token missing or invalid |
| 403 | `BOARD_NOT_FOUND` | Board not registered in `smart_boards` collection |
| 403 | `UNAUTHORIZED_HARDWARE` | Board isn't the one assigned to this classroom |
| 503 | `CACHE_UNAVAILABLE` | Redis down — retry |

---

### 2. Other Endpoints (Same Auth Pattern)

| Method | Endpoint | Purpose |
|--------|----------|---------|
| `POST` | `/api/v1/board/session/initiate` | Activate session with OTP |
| ~~`POST`~~ | ~~`/api/v1/board/session/attendance/record-live`~~ | ~~Record a student scan (optional auth)~~ |
| `POST` | `/api/v1/board/session/terminate` | End session |
| `GET` | `/api/v1/board/timetable` | Get today's schedule (no auth) |

---

## Flow Summary

```
BOOT
  │
  ├── Sign in with Firebase Auth (email + password)
  │       ↓
  ├── Store idToken
  │       ↓
  ├── Keep idToken for 1 hour (refresh via refreshToken)
  │       ↓
  └── All API calls:
      
      Authorization: Bearer <idToken>
```

## What NOT To Do

| ❌ Wrong | ✅ Correct |
|----------|-----------|
| `X-Board-ID: <hash>` header | `Authorization: Bearer <Firebase ID Token>` |
| `X-Device-ID: <mac>` header | (not needed) |
| Sending hardware fingerprint | (not needed) |
| Bypassing auth entirely | Always authenticate |

## Why Firebase Bearer Token?

| Property | Benefit |
|----------|---------|
| **Cryptographic** | Token is signed by Firebase — cannot be forged |
| **Expiring** | 1-hour TTL limits damage if leaked |
| **Revocable** | Disable board in Firebase Console → instant block |
| **Consistent** | Same pattern as faculty, student, admin APIs |
| **No secrets on wire** | Board ID is resolved server-side from token → no guessing |
