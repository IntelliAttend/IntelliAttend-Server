# SmartBoard Firebase Auth Migration

## Overview

The SmartBoard now authenticates **exactly like the Faculty and Student mobile apps** — using Firebase Auth with email/password.

```
BEFORE (Broken):  Custom JWT (2hr expiry) + X-Board-MAC (legacy)
AFTER (Working):  Firebase Auth (auto-refresh tokens, same as mobile)
```

## How Auth Works Now

### 1. SmartBoard Signs In With Email + Password

The SmartBoard uses Firebase Auth's `signInWithEmailAndPassword()` — the **exact same API** that the faculty and student mobile apps use.

```dart
// SmartBoard Flutter/Web code:
import 'package:firebase_auth/firebase_auth.dart';

final userCredential = await FirebaseAuth.instance.signInWithEmailAndPassword(
  email: 'IASB-4208@smartboard.intelliattend.com',
  password: 'the-board-password',
);

// Get the Firebase ID Token (auto-refreshed by SDK)
final idToken = await userCredential.user!.getIdToken();
```

### 2. Board Sends Firebase ID Token on Every Request

Same header format as mobile apps:

```
Authorization: Bearer <Firebase ID Token>
```

### 3. Server Validates Using firebase_admin.auth.verify_id_token()

The server's `get_current_board()` function (`app/core/security.py:86`) validates the token using the **same Firebase Admin SDK** that `get_current_user()` uses for mobile apps:

```python
# security.py — get_current_board()
decoded_token = firebase_auth.verify_id_token(id_token)
email = decoded_token.get("email")

# Look up board in smart_boards collection by email
board_query = db.collection("smart_boards").where("email", "==", email)
```

### 4. Token Refresh is Automatic

Firebase Auth SDK **automatically refreshes ID tokens** before they expire (~1 hour). The board never needs to manually refresh — just call `user.getIdToken()` and the SDK handles the rest.

## What Changed

### Removed (commented out, preserved for reference)

| Component | Why Removed |
|-----------|-------------|
| `verify_board_signature()` in `board.py` | Legacy X-Board-MAC auth — no expiry, but not Firebase-based |
| `BoardAuthService.register_board_with_otp()` | OTP + custom JWT registration — replaced by Firebase Auth account setup |
| `POST /board/refresh` | Custom JWT refresh — not needed, Firebase SDK auto-refreshes |
| `POST /board/register` | OTP-based registration — replaced by admin Firebase Auth provisioning |
| `InitiateRequest`, `BoardRegisterRequest`, `BoardRefreshRequest` | Legacy schemas for old auth flows |
| `get_current_board_optional()` | No longer needed — all endpoints require Firebase Auth |

### Updated

| Change | File |
|--------|------|
| `get_current_board()` now validates Firebase ID tokens | `app/core/security.py:86` |
| All board endpoints use `get_current_board` only (no legacy fallback) | `app/api/v1/board.py` |
| All board endpoints accept `Authorization: Bearer <Firebase ID Token>` | `app/api/v1/board.py` |
| Board lookup is by `email` field in `smart_boards` collection | `app/core/security.py:86` |

## SmartBoard Implementation Guide

### 1. Provision Firebase Auth Account (Admin/Setup)

When a SmartBoard is physically installed, create a Firebase Auth account:

```dart
import 'package:firebase_auth/firebase_auth.dart';

// Admin creates the board's account once during setup
await FirebaseAuth.instance.createUserWithEmailAndPassword(
  email: 'IASB-4208@smartboard.intelliattend.com',
  password: 'temporary-setup-password',
);
```

Then store the email in the board's `smart_boards` Firestore document:
```javascript
// Firestore: smart_boards/IASB-4208
{
  "board_id": "IASB-4208",
  "email": "IASB-4208@smartboard.intelliattend.com",  // ← This is critical
  "classroom_id": "room_4208",
  "status": "ACTIVE",
  ...
}
```

### 2. Board Startup Flow

```
1. BOARD BOOTS
   │
   ├── FirebaseAuth.instance.signInWithEmailAndPassword(email, password)
   │     ↓
   │     Firebase ID Token (auto-refreshed by SDK)
   │     ↓
   ├── GET /api/v1/board/ready
   │     Header: Authorization: Bearer <token>
   │     Response: { "status": "registered", "board_id": "IASB-4208" }
   │     ↓
   ├── GET /api/v1/board/sync-context
   │     Header: Authorization: Bearer <token>
   │     Response: { "schedule": {...}, "location": {...}, "server_time": "..." }
   │     ↓
   └── POST /api/v1/board/heartbeat (every 5 min)
         Header: Authorization: Bearer <token>
         Body: { "screenState": "IdleScreen", "uptimeSeconds": 123, "appVersion": "1.0" }
```

### 3. Session Flow

```
1. FACULTY STARTS SESSION
   │
   ├── GET /api/v1/board/preflight?slot_id=SLOT_...
   │     Header: Authorization: Bearer <token>
   │     Response: { "session_id": "abc123", "status": "ready" }
   │     ↓
   ├── POST /api/v1/board/session/initiate
   │     Header: Authorization: Bearer <token>
   │     Body: { "otp": "123456" }
   │     Response: { "session_id": "abc123", "session_secret_half1": "...", ... }
   │     ↓
   └── POST /api/v1/board/session/terminate
         Header: Authorization: Bearer <token>
         Body: { "session_id": "abc123" }
```

### 4. Sending Requests (Dart/Flutter Example)

```dart
import 'package:firebase_auth/firebase_auth.dart';
import 'package:http/http.dart' as http;

class SmartBoardApi {
  final _auth = FirebaseAuth.instance;
  static const _baseUrl = 'https://api-dev.balaseetharamanjaneyulu.com';

  Future<Map<String, String>> _authHeaders() async {
    final token = await _auth.currentUser?.getIdToken();
    return {
      'Authorization': 'Bearer $token',
      'Content-Type': 'application/json',
    };
  }

  Future<Map<String, dynamic>> heartbeat() async {
    final headers = await _authHeaders();
    final response = await http.post(
      Uri.parse('$_baseUrl/api/v1/board/heartbeat'),
      headers: headers,
      body: jsonEncode({
        'screenState': 'IdleScreen',
        'uptimeSeconds': 123,
        'appVersion': '1.0.0',
      }),
    );
    return jsonDecode(response.body);
  }

  Future<void> signIn(String email, String password) async {
    await _auth.signInWithEmailAndPassword(
      email: email,
      password: password,
    );
  }
}
```

## Key Differences From Old Auth

| Aspect | Old (Custom JWT) | New (Firebase Auth) |
|--------|------------------|---------------------|
| **Token type** | HMAC-signed JWT (HS256) | Firebase ID Token (RS256) |
| **Token expiry** | 2 hours (`JWT_EXPIRES_IN`) | ~1 hour (Google-managed) |
| **Refresh mechanism** | Manual `/board/refresh` | Automatic (Firebase SDK) |
| **Registration** | OTP + fingerprint | Firebase Auth email/password |
| **Auth header** | `Authorization: Bearer <jwt>` | Same (but token is different) |
| **Server validation** | `jose.jwt.decode()` with `JWT_SECRET` | `firebase_admin.auth.verify_id_token()` |
| **Board lookup** | By `board_id` field | By `email` field in `smart_boards` |

## What The SmartBoard Firmware Must Do

1. **Add firebase_auth dependency** (same as mobile apps)
2. **Store board email + password** securely (keychain/keystore)
3. **Call `signInWithEmailAndPassword()` on boot**
4. **Use `user.getIdToken()` for auth header** on every request
5. **Handle token expiry** — Firebase SDK does this automatically, but catch `FirebaseAuthException` for invalid credentials

## File Reference

| File | Purpose |
|------|---------|
| `app/core/security.py` (line 86) | `get_current_board()` — validates Firebase ID token, looks up board by email |
| `app/api/v1/board.py` | All SmartBoard endpoints — Firebase Auth only |
| `app/core/firebase.py` | Firebase Admin SDK initialization |
