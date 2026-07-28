# SmartBoard Client Handoff Report

**Date**: 2026-07-24
**From**: Server Team
**To**: SmartBoard Flutter Team
**Subject**: Registration flow — ID + Password only (no OTP)

---

## Registration Flow (Current)

The board authenticates with Firebase (email + password). **No OTP step.** The server issues a `verification_token` directly after login, and the board uses it to complete registration.

### Step-by-step

```
BOOT
  │
  ├── 1. Firebase sign-in (email + password)
  │       POST https://identitytoolkit.googleapis.com/v1/accounts:signInWithPassword?key=<API_KEY>
  │       → idToken
  │
  ├── 2. Register/login check
  │       POST https://api.intelliattend.app/api/v1/device/register/login
  │       Authorization: Bearer <idToken>
  │       → { is_registered, verification_token, smart_board_id, classroom_id }
  │
  ├── 3. If is_registered == true → done, use classroom_id
  │
  ├── 4. If is_registered == false → call register/complete
  │       POST https://api.intelliattend.app/api/v1/device/register/complete
  │       Authorization: Bearer <idToken>
  │       Body: { smart_board_id, hardware_id, verification_token, metadata }
  │       → board_profile created, status = active
  │
  └── 5. Start session (attendance mode)
```

### What Changed (removed OTP)

| Old Flow | New Flow |
|----------|----------|
| POST /register/login → OTP sent to admin email | POST /register/login → verification_token returned |
| Admin shares OTP verbally | No admin involvement needed |
| POST /register/verify → verification_token | **Removed** |
| POST /register/complete → board registered | POST /register/complete → board registered (same) |

---

## Endpoint Reference

### POST /api/v1/device/register/login

Checks if the board is registered. If not, issues a `verification_token` for `register/complete`.

**Headers:**
| Header | Value |
|--------|-------|
| Authorization | `Bearer <Firebase ID Token>` |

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

**Error:**
| Code | Detail | Meaning |
|------|--------|---------|
| 401 | Missing/invalid Firebase token | Board not authenticated |
| 403 | Role not board | Firebase user role is not "board" |
| 403 | User inactive | Board user account is disabled |

---

### POST /api/v1/device/register/complete

Creates or updates the board's hardware profile. Use the `verification_token` from `/register/login`.

**Headers:**
| Header | Value |
|--------|-------|
| Authorization | `Bearer <Firebase ID Token>` |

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

**Error:**
| Code | Detail | Meaning |
|------|--------|---------|
| 401 | Invalid verification token | Token expired (15 min TTL) or wrong board_id |
| 404 | Board user not found | Firebase UID not in users table |

---

## Firebase Account Setup

Each board gets a Firebase Auth account with role `board`.

| Board ID | Email | Firebase UID | Password |
|----------|-------|--------------|----------|
| IASB-HIPQ3 | iasb-hipq3@smartboard.intelliattend.com | 4Sd4TPtR6RT9syTsaRP9BpPleAk1 | 123456789000 |
| IASB-HPIQ3 | iasb-hpiq3@smartboard.intelliattend.com | qO5RgD95ecODm7dMn9SWI2OZWxw2 | 123456789000 |

**Firebase Project:** `intelliattend-a2564`

### Provisioning a new board

1. Create Firebase Auth user: email = `iasb-<BOARD_ID>@smartboard.intelliattend.com`, password = `<password>`
2. Create PostgreSQL user: `INSERT INTO users (id, firebase_uid, email, name, role, auth_status, is_active, institution_id) VALUES ('<BOARD_ID>', '<firebase_uid>', '<email>', '<Board Name>', 'board', 'active', true, 'mrcet')`
3. Board calls POST /register/login → gets verification_token
4. Board calls POST /register/complete → board_profile created

---

## Flutter Implementation

### Firebase Init

```dart
import 'package:firebase_core/firebase_core.dart';

await Firebase.initializeApp();
```

### Sign in at boot

```dart
import 'package:firebase_auth/firebase_auth.dart';

final userCredential = await FirebaseAuth.instance.signInWithEmailAndPassword(
  email: 'iasb-HPIQ3@smartboard.intelliattend.com',
  password: '123456789000',
);

final idToken = await userCredential.user!.getIdToken();
```

### Check registration + register

```dart
final response = await http.post(
  Uri.parse('https://api.intelliattend.app/api/v1/device/register/login'),
  headers: {
    'Authorization': 'Bearer $idToken',
    'Content-Type': 'application/json',
  },
);

final data = jsonDecode(response.body);

if (data['is_registered'] == false && data['verification_token'] != null) {
  // Complete registration
  final registerResponse = await http.post(
    Uri.parse('https://api.intelliattend.app/api/v1/device/register/complete'),
    headers: {
      'Authorization': 'Bearer $idToken',
      'Content-Type': 'application/json',
    },
    body: jsonEncode({
      'smart_board_id': data['smart_board_id'],
      'hardware_id': '<hardware_fingerprint>',
      'verification_token': data['verification_token'],
      'metadata': {
        'brand': 'Samsung',
        'model': 'QM75R',
        'os_name': 'Android',
        // ... other device info
      },
    }),
  );
}
```

### Token refresh (automatic)

Firebase SDK refreshes ID tokens (~1 hour expiry) automatically. Just call `user.getIdToken()` before each request if needed.

---

## Environment Config

| Key | Value |
|-----|-------|
| Firebase Project ID | `intelliattend-a2564` |
| Firebase Auth Domain | `intelliattend-a2564.firebaseapp.com` |
| API Base URL | `https://api.intelliattend.app` |

---

## Reference Docs

| Doc | Path |
|-----|------|
| Auth API Reference | `docs/technical/SMARTBOARD_AUTH_API.md` |
| Firebase Auth Migration | `docs/smartboard/FIREBASE_AUTH_MIGRATION.md` |
| Server Changes Changelog | `docs/smartboard/SERVER_SMARTBOARD_CHANGES.md` |

---

## Server Status (verified)

| Check | Status |
|-------|--------|
| Health endpoint | `{"status":"ok"}` |
| Container running | `intelliattend-backend` healthy |
| Firebase credentials | `/app/serviceAccountKey.json` exists |
| PostgreSQL | Connected |
| Redis | Connected |
