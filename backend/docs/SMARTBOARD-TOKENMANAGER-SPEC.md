# SmartBoard `TokenManager` — Implementation Spec

**Date:** 2026-06-16
**For:** SmartBoard Firmware Team (Flutter/Dart, Windows .EXE)
**Server Contact:** Backend Team

---

## 1. Problem

The SmartBoard has **two HTTP stacks** (`http.Client` + `Dio`) that fetch tokens
differently. One path (`getValidAccessToken`) is cache-only and never triggers a
refresh, causing 401s after 1 hour. Neither path retries on 401.

The server's auth is already unified and correct — this is a **client-only fix**.

---

## 2. Architecture

```
                    ┌──────────────────────────────┐
                    │       TokenManager            │
                    │     (pure Dart, singleton)    │
                    │                              │
                    │  getValidToken(forceRefresh)  │
                    │    ├─ memory cache (5min buf) │
                    │    ├─ _refreshAccessToken()   │
                    │    └─ executeHardReAuth()     │
                    └──────────┬───────────────────┘
                               │
              ┌────────────────┼────────────────┐
              ▼                ▼                ▼
      ApiService         AuthInterceptor    HeartbeatService
     (http.Client)         (Dio)             (periodic ping)
```

---

## 3. `TokenManager` Implementation

**File:** `lib/core/auth/token_manager.dart`

### 3.1 Token Lifecycle

```
getValidToken(forceRefresh: false)
  │
  ├─ forceRefresh=true? ──→ skip cache, go to refresh
  │
  ├─ cache has valid token with >5min runway? ──→ return cached
  │
  ├─ refresh token exists? ──→ call _refreshAccessToken()
  │     ├─ success ──→ persist, return new token
  │     └─ failure ──→ fall through to hard re-auth
  │
  └─ executeHardReAuth()
        └─ signInWithPassword(email, password) via REST
              ├─ success ──→ persist both tokens, return idToken
              └─ failure ──→ throw (terminal unrecoverable)
```

### 3.2 API Contract

| Method | Params | Returns | When |
|--------|--------|---------|------|
| `getValidToken()` | `forceRefresh` (bool, default false) | `Future<String>` — valid Firebase ID token | Every outbound HTTP call |
| `executeHardReAuth()` | none | `Future<String>` — fresh ID token | When refresh token is revoked/expired |

### 3.3 Key Details

- **5-minute buffer** guarantees the token is refreshed before Google rejects it
  (systems with reliable NTP). For clock-drifted boards, `forceRefresh` provides
  the escape hatch.
- **`_refreshAccessToken`** calls
  `POST securetoken.googleapis.com/v1/token` with `grant_type=refresh_token`.
- **`executeHardReAuth`** calls
  `POST identitytoolkit.googleapis.com/v1/accounts:signInWithPassword` with email+password
  from hardware-pinned secure storage.
- **Storage:** `flutter_secure_storage` (DPAPI on Windows). Keys:
  `access_token`, `refresh_token`, `token_expiry`, `board_email`, `board_password`.

---

## 4. Integration Points

### 4.1 `AuthInterceptor` (Dio stack) — 401 Replay

```dart
@override
void onError(DioException err, ErrorInterceptorHandler handler) async {
  if (err.response?.statusCode == 401) {
    try {
      final freshToken = await TokenManager().getValidToken(forceRefresh: true);
      err.requestOptions.headers['Authorization'] = 'Bearer $freshToken';
      final response = await Dio().fetch(err.requestOptions);
      return handler.resolve(response);
    } catch (_) {
      return handler.reject(err);
    }
  }
  return handler.next(err);
}
```

### 4.2 `ApiService` (http.Client stack)

Replace `SecureStorageService.getValidAccessToken()` with
`TokenManager().getValidToken()`:

```dart
Future<Map<String, String>> _authHeaders() async {
  final token = await TokenManager().getValidToken();
  return {'Authorization': 'Bearer $token', ...};
}
```

### 4.3 `HeartbeatService` — Periodic Force-Refresh

Every 10th heartbeat (approx 5 min at 30s interval), call
`getValidToken(forceRefresh: true)`. On failure, attempt
`getValidToken(forceRefresh: true)` once before declaring offline.

---

## 5. Server Side — No Changes

The server already:
- Verifies Firebase ID tokens via `firebase_admin.verify_id_token()`
- Uses `get_current_user()` + `role_checker(["board"])` — same as phones
- Returns 401 if token is expired or invalid

The board simply needs to **always send a non-expired token**. `TokenManager`
guarantees this.

---

## 6. Testing Checklist

| Test | Expected |
|------|----------|
| Board boots, signs in, hits `/ready` | 200 OK |
| Wait 65 min, hit any endpoint | 200 OK (token auto-refreshed) |
| Manually corrupt refresh token in storage | Self-heals via email+password, then 200 OK |
| Kill WiFi for 60s, restore, hit endpoint | 200 OK (retry + refresh works) |
| Run 24h soak with heartbeat logging | Zero 401s in logs |
