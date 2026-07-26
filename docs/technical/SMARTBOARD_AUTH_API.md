# SmartBoard API — Authentication & Endpoints

## Base URL
```
https://api.intelliattend.app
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
| Email | `iasb-hpiq3@smartboard.intelliattend.com` |
| Password | Set during provisioning (stored securely on the board) |

**Step 1 — Sign in once at boot (or when token expires):**

```
POST https://identitytoolkit.googleapis.com/v1/accounts:signInWithPassword?key=<API_KEY>
Content-Type: application/json

{
  "email": "iasb-hpiq3@smartboard.intelliattend.com",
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
POST https://securetoken.googleapis.com/v1/token?key=<API_KEY>
Content-Type: application/json

{
  "grant_type": "refresh_token",
  "refreshToken": "<refreshToken from sign-in>"
}
```

> **Important:** Never hardcode the API key. The password must be stored securely (keychain / encrypted storage).

---

## Registration Flow (No OTP)

### 1. POST /api/v1/device/register/login

Checks if the board is registered. If not, issues a `verification_token`.

**Headers:**
| Header | Value |
|--------|-------|
| `Authorization` | `Bearer <Firebase ID Token>` |

**Response (registered):**
```json
{
  "is_registered": true,
  "smart_board_id": "IASB-HPIQ3",
  "classroom_id": "room_4210",
  "verification_token": null,
  "message": null
}
```

**Response (not registered):**
```json
{
  "is_registered": false,
  "smart_board_id": "IASB-HPIQ3",
  "classroom_id": null,
  "verification_token": "eyJhbGciOiJSUzI1NiIsInR5cCI6IkpXVCJ9...",
  "message": null
}
```

### 2. POST /api/v1/device/register/complete

Creates the board's hardware profile. Only call this when `is_registered == false`.

**Headers:**
| Header | Value |
|--------|-------|
| `Authorization` | `Bearer <Firebase ID Token>` |

**Body:**
```json
{
  "smart_board_id": "IASB-HPIQ3",
  "hardware_id": "24b7fc146fc07bb785558998dbc2848b26b6e93629f3cc05299ac4223fb209df",
  "verification_token": "eyJhbGciOiJSUzI1NiIsInR5cCI6IkpXVCJ9...",
  "metadata": {
    "brand": "Samsung",
    "model": "QM75R",
    "os_name": "Android",
    "os_version": "11",
    "cpu_model": "ARM Cortex-A72",
    "cpu_cores": 4,
    "ram_gb": 4,
    "device_name": "Room 4210 Board",
    "firmware_version": "1.2.0"
  }
}
```

**Response 200 OK:**
```json
{
  "status": "registered",
  "smart_board_id": "IASB-HPIQ3",
  "hardware_id": "24b7fc14...",
  "classroom_id": "room_4210"
}
```

---

## Session Endpoints (After Registration)

### 3. POST /api/v1/board/session/initiate

Activate a session with the OTP displayed on the faculty's portal.

**Headers:**
| Header | Value |
|--------|-------|
| `Authorization` | `Bearer <Firebase ID Token>` |

**Body:**
```json
{
  "otp": "371571"
}
```

**Response 200 OK:**
```json
{
  "session_id": "33dca24bda7fc8202202",
  "session_secret_half1": "a1b2c3d4...",
  "classroom_id": "room_4210",
  "section_id": "CSE-AIML-A_2025",
  "subject_id": "R22A6951",
  "slot_id": "SLOT_CSE-AIML-A_2025_Friday_P1",
  "faculty_id": "fac03@mrcet.ac.in",
  "expires_at": "2026-05-12T18:07:00Z",
  "ttl_seconds": 7200
}
```

### 4. POST /api/v1/board/session/terminate

End an active session.

### 5. POST /api/v1/board/heartbeat

Send device health telemetry (every 30s while active).

---

## Flow Summary

```
BOOT
  │
  ├── Sign in with Firebase Auth (email + password)
  │       ↓
  ├── Store idToken + refreshToken
  │       ↓
  ├── POST /register/login
  │       ├── is_registered=true  → skip to session mode
  │       └── is_registered=false → POST /register/complete
  │                                   ↓
  │                               Board registered
  │
  └── Session mode:
        ├── Wait for faculty OTP
        ├── POST /session/initiate (with OTP)
        ├── Display attendance
        ├── POST /heartbeat (every 30s)
        └── POST /session/terminate (when done)
```

## What NOT To Do

| ❌ Wrong | ✅ Correct |
|----------|-----------|
| `X-Board-ID: <hash>` header | `Authorization: Bearer <Firebase ID Token>` |
| `X-Device-ID: <mac>` header | (not needed) |
| Sending hardware fingerprint in header | (only in register/complete body) |
| Bypassing auth entirely | Always authenticate |
| Calling /register/verify | **Removed** — not needed |
| Expecting OTP from admin | Verification token returned directly by /register/login |

## Why Firebase Bearer Token?

| Property | Benefit |
|----------|---------|
| **Cryptographic** | Token is signed by Firebase — cannot be forged |
| **Expiring** | 1-hour TTL limits damage if leaked |
| **Revocable** | Disable board in Firebase Console → instant block |
| **Consistent** | Same pattern as faculty, student, admin APIs |
| **No secrets on wire** | Board ID is resolved server-side from token → no guessing |
