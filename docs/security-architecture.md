# IntelliAttend Security Architecture & Auth Flows

> **Version:** 4.1.0  
> **Last updated:** 2025-06-10

---

## Table of Contents

1. [Infrastructure Overview](#1-infrastructure-overview)
2. [Firestore Collections & Data Model](#2-firestore-collections--data-model)
3. [Registration Flow (3-Step)](#3-registration-flow-3-step)
4. [Login Flows (3 Paths)](#4-login-flows-3-paths)
5. [Password Reset Flow](#5-password-reset-flow)
6. [Security Layers](#6-security-layers)
7. [Threat Model & Mitigations](#7-threat-model--mitigations)
8. [Key Configuration Parameters](#8-key-configuration-parameters)

---

## 1. Infrastructure Overview

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                              MOBILE APP                                      │
│  ┌─────────────────────┐   ┌─────────────────────┐   ┌───────────────────┐  │
│  │  Firebase Auth SDK  │   │  IntelliAttend App  │   │  Device Security  │  │
│  │  (email/password    │   │  (Flutter)           │   │  - device_id      │  │
│  │   + ID token gen)   │   │                     │   │  - fingerprint     │  │
│  └────────┬────────────┘   └────────┬────────────┘   │  - OS version     │  │
│           │                         │                 │  - rooted check   │  │
│           ▼                         ▼                 └───────────────────┘  │
│  ┌──────────────────────────────────────────────────────────────────────┐   │
│  │  Outbound: POST /api/v1/auth/*  +  Firebase ID Token in Bearer     │   │
│  │            X-Device-ID header on every request                     │   │
│  └──────────────────────────────────────────────────────────────────────┘   │
└─────────────────────────────────────────────────────────────────────────────┘
                                    │ HTTPS
                                    ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                          BACKEND (FastAPI + Uvicorn)                         │
│                                                                             │
│  ┌─────────────────────────────────────────────────────────────────────────┐│
│  │  Middleware Stack                                                        ││
│  │  ┌────────────┐ ┌──────────────┐ ┌──────────────┐ ┌──────────────────┐ ││
│  │  │ Security   │ │ SlowAPI      │ │ CORS         │ │ Exception        │ ││
│  │  │ Headers    │ │ Rate Limiter │ │ (allowlist)  │ │ Handler          │ ││
│  │  └────────────┘ └──────────────┘ └──────────────┘ └──────────────────┘ ││
│  └─────────────────────────────────────────────────────────────────────────┘│
│                                                                             │
│  ┌─────────────────────────────────────────────────────────────────────────┐│
│  │  Auth Guard (get_current_user) - on every protected route               ││
│  │  1. Cache lookup (TTLCache, 300s)                                        ││
│  │  2. Firebase ID token verification                                       ││
│  │  3. User resolution (firebase_uid → email → roll_number)                ││
│  │  4. JTI blacklist check (Redis → Firestore)                             ││
│  │  5. User-level kill switch (Redis)                                      ││
│  │  6. Account status (BLOCKED/ACTIVE)                                     ││
│  │  7. Zero-Trust Hardware Binding (X-Device-ID header)                    ││
│  └─────────────────────────────────────────────────────────────────────────┘│
│                                                                             │
│  ┌─────────────────────────────────────────────────────────────────────────┐│
│  │  Data Stores                                                             ││
│  │  ┌──────────────────────┐  ┌──────────────────┐  ┌──────────────────┐  ││
│  │  │  Firestore (primary) │  │  Redis (fast)    │  │  In-Memory       │  ││
│  │  │  - users/{email}     │  │  - OTPs (30s TTL)│  │  Auth cache      │  ││
│  │  │  - students/{email}  │  │  - JTI blacklist  │  │  (1000 entries,  │  ││
│  │  │  - faculties/{email} │  │  - Kill switches  │  │   300s TTL)      │  ││
│  │  │  - token_blacklist   │  │                   │  │                  │  ││
│  │  │  - smart_boards      │  └──────────────────┘  └──────────────────┘  ││
│  │  └──────────────────────┘                                              ││
│  └─────────────────────────────────────────────────────────────────────────┘│
│                                                                             │
│  ┌─────────────────────────────────────────────────────────────────────────┐│
│  │  External: Firebase Admin SDK (Auth create/update, ID token verify)     ││
│  └─────────────────────────────────────────────────────────────────────────┘│
└─────────────────────────────────────────────────────────────────────────────┘
```

### Dependencies

| Component | Purpose | Critical? |
|-----------|---------|-----------|
| Firebase Admin SDK | ID token verification, Auth account CRUD | Yes |
| Firestore (AsyncClient) | User data, profiles, blacklist | Yes |
| Redis | OTP storage (30s TTL), JTI blacklist, kill switches | Yes (auth) |
| Mailtrap/SMTP | OTP email delivery | No (fallback: debug OTP) |

---

## 2. Firestore Collections & Data Model

### `users/{email}` (Primary Auth Collection)

| Field | Type | Description |
|-------|------|-------------|
| `email` | `string` | Normalized email (doc ID) |
| `role` | `string` | `student`, `faculty`, `admin`, `super_admin` |
| `password_hash` | `string` | pbkdf2_sha256 hash (local auth fallback) |
| `firebase_uid` | `string` | Firebase Auth UID (for token revocation) |
| `account_status` | `string` | `PENDING_REGISTRATION`, `ACTIVE`, `BLOCKED` |
| `is_registered` | `boolean` | Device binding complete |
| `device_id` | `string` | Bound device ID |
| `device_fingerprint` | `string` | SHA-256 device fingerprint |
| `device_brand` | `string` | e.g. `Realme` |
| `device_model` | `string` | e.g. `RMX3471` |
| `os_version` | `string` | e.g. `14` |
| `is_rooted` | `boolean` | Root/jailbreak detection flag |
| `biometrics_enabled` | `boolean` | Device biometric capability |
| `pin_verified_at` | `timestamp` | When OTP was verified |
| `last_device_registration_at` | `timestamp` | Last device binding time |
| `bypass_cooldown_until` | `timestamp` | Admin bypass expiry |
| `section_id` | `string` | e.g. `CSE-AIML-A_2025` |
| `name` | `string` | Display name |
| `last_login` | `timestamp` | Last login timestamp |
| `account_locked` | `boolean` | Admin lock flag |

### `students/{email}` (Canonical Student Profile)

Same fields as `users/{email}` + student-specific academic fields. Dual-written during registration alongside `users/{email}`.

### `token_blacklist/{jti}` (Durable Blacklist)

| Field | Type | Description |
|-------|------|-------------|
| `jti` | `string` | JWT ID (doc ID) |
| `blacklisted_at` | `timestamp` | When revoked |
| `expires_at` | `timestamp` | Natural token expiry |

### `smart_boards/{id}` (Board Registry)

| Field | Type | Description |
|-------|------|-------------|
| `email` | `string` | Board email (for Firebase auth) |
| `device_id` | `string` | Board hardware ID |

---

## 3. Registration Flow (3-Step)

### Overview

```
User → POST /login-or-onboard → needs_registration: true
  → POST /student/register/initiate  → OTP sent (debug_otp returned)
  → POST /student/register/verify    → pin_verified_at set
  → POST /student/register/complete  → Device bound, Firebase UID synced
  → Done
```

### Step 1: Initiate (`POST /student/register/initiate`)

**Rate limited:** 5/min per IP

```
Request:  { "email": "23n31a6645@mrcet.ac.in" }
Response: { "status": "success", "debug_otp": "594990", "id": "23n31a6645@mrcet.ac.in" }
```

1. **`resolve_identifier(email)`** — validates `@mrcet.ac.in` domain against tenant config
2. Creates/updates `users/{email}` doc with `account_status: PENDING_REGISTRATION`
3. **Device cooldown check** — if already registered, checks `last_device_registration_at` against `device_registration_cooldown_hours` (default **48h**). Can be bypassed by `bypass_cooldown_until` timestamp (admin override)
4. Generates 6-digit OTP via `OTPService`, stored in Redis with **30s TTL**
5. Sends email via `send_otp_email` (async, fire-and-forget)

### Step 2: Verify (`POST /student/register/verify`)

**Rate limited:** 5/min per IP

```
Request:  { "email": "23n31a6645@mrcet.ac.in", "otp": "594990" }
Response: { "status": "success", "message": "PIN verified.", "email": "23n31a6645@mrcet.ac.in" }
```

1. Calls `OTPService.verify_otp()` — checks Redis for matching OTP
2. **Max 3 attempts** — auto-deletes Redis key after 3 failures
3. On success: sets `pin_verified_at` on `users/{email}`

### Step 3: Complete (`POST /student/register/complete`)

```
Request: {
  "email": "23n31a6645@mrcet.ac.in",
  "password": "securePass123!",
  "device_info": {
    "device_id": "UKQ1.230924.001",
    "device_fingerprint": "a1b2c3d4...",
    "device_brand": "Realme",
    "device_model": "RMX3471",
    "os_version": "14",
    "biometrics_enabled": true,
    "is_rooted": false
  }
}
Headers: Authorization: Bearer <Firebase ID Token> (optional — bypasses PIN gate)
```

**Validation pipeline:**

| # | Check | Error | Severity |
|---|-------|-------|----------|
| 0 | **Idempotency** — if `is_registered=True` already, return existing profile | — | Info |
| 1 | **Auth gate** — `firebase_id_token` (verify + email match) **OR** `pin_verified_at` required | `INVALID_FIREBASE_TOKEN`, `PIN_VERIFICATION_REQUIRED` | Critical |
| 2 | **Hardware identity** — `device_id` and `device_fingerprint` must be present and non-trivial | `INVALID_HARDWARE_DATA` | High |
| 3 | **Rooted device** — `is_rooted=true` rejected | `ROOTED_DEVICE_REJECTED` (logged as CRITICAL security event) | Critical |
| 4 | **Duplicate device** — `device_id` already bound to another email | `DEVICE_ALREADY_BOUND` | High |
| 5 | **Firebase Auth sync** — create/update Firebase Auth account, set custom `role` claim | Logged as warning (non-blocking) | Medium |
| 6 | **Password hash** — pbkdf2_sha256 stored in Firestore as local fallback | — | Info |

**Dual-write:** Atomically writes to all three collections:
- `users/{email}` — primary auth record
- `students/{email}` — canonical profile
- `student_profiles/{email}` — legacy (migration bridge)

Returns Firebase **custom token** so the app can sign in immediately without re-entering password.

---

## 4. Login Flows (3 Paths)

### Path A: Email + Password (`POST /login-or-onboard`)

**Rate limited:** 10/min per token-hash

**Primary entry point for the student app.** Unified handler for both first-time and returning logins.

```
Request: {
  "email": "23n31a6645@mrcet.ac.in",
  "password": "1234567890",
  "device_id": "UKQ1.230924.001",
  "device_fingerprint": "a1b2c3d4..."
}
```

**Decision tree:**

```
                    ┌──────────────────────┐
                    │  Password valid?      │
                    │  (pbkdf2_sha256)      │
                    └──────────┬───────────┘
                               │
                    ┌──────────▼───────────┐
                    │  Account locked?      │──→ 403 ACCOUNT_LOCKED
                    └──────────┬───────────┘
                               │
                    ┌──────────▼───────────┐
                    │  is_registered?       │
                    └──────────┬───────────┘
                               │
              ┌────────────────┼────────────────┐
              ▼                ▼                ▼
        YES, SAME FP     YES, DIFF FP       NO
        ────────────     ────────────     ──────────
        Normal login     Last-Login-Wins  needs_registration: true
        → DASHBOARD      Kick old device  → firebase_uid sent
                         Rebind new dev   → client runs OTP flow
                         → DASHBOARD

```

**Key detail — `_ensure_firebase_uid`:** If the user has no `firebase_uid`, creates a Firebase Auth account on the fly using `auth.create_user()`. This is critical — the phone's Firebase Auth SDK cannot sign in without an existing Firebase Auth account.

### Path B: Firebase ID Token (`POST /firebase-login`)

**Rate limited:** 10/min per token-hash

```
Request: {
  "token": "<Firebase ID Token>",
  "role": "student",
  "device_info": { ... }
}
```

1. Verifies Firebase ID token via Admin SDK
2. **Domain enforcement** — only `@mrcet.ac.in` emails
3. Resolves `primary_id` (roll number for students)
4. If no `users/{id}` doc → `REGISTRATION_REQUIRED`
5. **Hardware binding gate:**
   - Same device → normal login
   - Different device → **Last-Login-Wins**: revoke old session via Redis kill switch, rebind device, audit `LAST_LOGIN_WINS_KICK_OLD`
   - Registered account, no device info → `DEVICE_INFO_REQUIRED`
6. Generates JWT access + refresh tokens

### Path C: Firebase Onboard (`POST /firebase-onboard`)

Bypasses OTP entirely for Firebase-authenticated users. Calls `complete_registration()` with the Firebase ID token as the auth gate (instead of `pin_verified_at`).

---

## 5. Password Reset Flow

### Step 1: Forgot (`POST /forgot-password`)

**Rate limited:** 3/min per IP — strict to prevent enumeration

### Step 2: Verify OTP (`POST /reset-password/verify`)

**Rate limited:** 5/min per IP

Returns a **reset token** (JWT, 15-min TTL, unique `jti`) — not the actual password. This extra indirection prevents OTP reuse.

### Step 3: Complete (`POST /reset-password/complete`)

**Rate limited:** 5/min per IP

- If user has `firebase_uid` → updates password in Firebase Auth directly, **deletes** `password_hash` from Firestore
- If no `firebase_uid` → updates `password_hash` in Firestore
- **Reset token JTI blacklisted** — prevents token replay even within the 15-min window

---

## 6. Security Layers

### Layer 1: Transport & HTTP Security

| Header | Value |
|--------|-------|
| `X-Content-Type-Options` | `nosniff` |
| `X-Frame-Options` | `DENY` |
| `X-XSS-Protection` | `1; mode=block` |
| `Strict-Transport-Security` | `max-age=63072000; includeSubDomains; preload` |
| `Referrer-Policy` | `strict-origin-when-cross-origin` |
| `Permissions-Policy` | `camera=(), microphone=(), geolocation=(self), interest-cohort=()` |
| `Cross-Origin-Opener-Policy` | `same-origin` |
| `Cross-Origin-Resource-Policy` | `same-origin` |

### Layer 2: Rate Limiting

| Route | Limit | Key | Rationale |
|-------|-------|-----|-----------|
| `POST /login-or-onboard` | 10/min | Bearer-token hash | Per-user, not per-IP |
| `POST /login` | 10/min | Bearer-token hash | Per-user |
| `POST /firebase-login` | 10/min | Bearer-token hash | Per-user |
| `POST /student/register/initiate` | 5/min | IP | Registration is IP-bound |
| `POST /faculty/register/initiate` | 5/min | IP | Registration is IP-bound |
| `POST /student/register/verify` | 5/min | IP | OTP brute-force protection |
| `POST /faculty/register/verify` | 5/min | IP | OTP brute-force protection |
| `POST /forgot-password` | 3/min | IP | Strict — enumeration prevention |
| `POST /reset-password/verify` | 5/min | IP | OTP brute-force protection |
| `POST /reset-password/complete` | 5/min | IP | Token brute-force protection |

**Hostel WiFi NAT mitigation:** Authenticated routes key rate limits by SHA-256 hash of the Bearer token, not IP. 500 students behind one NAT each get independent buckets.

### Layer 3: Authentication Guard (`get_current_user`)

Executed on every protected route in this order:

```
Request with Bearer token + X-Device-ID header
  │
  ├─ 0. In-memory cache lookup (TTLCache, 300s TTL, 1000 entries)
  │     └─ Cache hit → skip all downstream checks
  │
  ├─ 1. Firebase ID token verification
  │     └─ Uses firebase_admin.auth.verify_id_token()
  │     └─ Extracts uid, email, jti
  │
  ├─ 2. User resolution (3 fallbacks):
  │     a. firebase_uid → users/{uid}
  │     b. email → users/{email}
  │     c. roll_number → users/{roll} (legacy)
  │     └─ Backfills firebase_uid on users doc if missing
  │
  ├─ 3. JTI blacklist check (Redis → Firestore failover)
  │     └─ Fail-closed: if both backends down, treat as blacklisted
  │
  ├─ 4. User-level kill switch (Redis)
  │     └─ Set by revoke_all_user_tokens() on device swap
  │     └─ Also individually blacklists current JTI
  │
  ├─ 5. Account status enforcement
  │     └─ BLOCKED → 403 ACCOUNT_SUSPENDED
  │     └─ Reads account_status (canonical) with status legacy fallback
  │
  ├─ 6. Zero-Trust Hardware Binding
  │     └─ Compares X-Device-ID against registered device_id
  │     └─ Mismatch → 401 + HARDWARE_MISMATCH audit
  │     └─ Skipped for /register-device endpoint
  │
  └─ Returns UserProfile → caches it → proceeds to handler
```

### Layer 4: Registration Security Gates

| Gate | Implementation | Why |
|------|---------------|-----|
| **Domain enforcement** | `resolve_identifier()` checks tenant config | Only @mrcet.ac.in |
| **OTP expiry** | 30s TTL in Redis | Short window limits brute force |
| **OTP max attempts** | 3 tries then auto-delete | Prevents OTP guessing |
| **Device cooldown** | 48h default, configurable per tenant | Prevents rapid re-registration |
| **Rooted device** | Server-side `is_rooted` check + CRITICAL alert | Jailbroken devices rejected |
| **Duplicate device** | `device_id` uniqueness across all users | One device = one account |
| **Auth gate** | Firebase ID token OR `pin_verified_at` | Proof of email ownership |
| **Hardware identity** | `device_id` + `device_fingerprint` required | Prevents virtual/emulated registration |

### Layer 5: Session Management

**Last-Login-Wins:** When a registered user logs in from a new device:
1. Old session tokens revoked via Redis kill switch (`revoked_user:{uid}`)
2. Device binding rewritten to new device
3. `LAST_LOGIN_WINS_KICK_OLD` audit event logged
4. New session proceeds normally

**Token Rotation:** Each refresh token request:
1. Decodes old refresh token, extracts `jti`
2. Blacklists old `jti` in Redis + Firestore
3. Issues new access + refresh tokens (new `jti`)

**User-Level Kill Switch (Redis):**
- Recipe: `SET revoked_user:{uid} "1" EX {JWT_EXPIRES_IN}`
- Checked on every request via `is_user_revoked()`
- Auto-cleans after JWT expiry (no manual cleanup)

### Layer 6: RBAC

```python
role_checker(["admin"])
role_checker(["admin", "super_admin"])
role_checker(["student"])
```

Firebase custom claims (`role`) are set during registration and verified on each request through the `get_current_user` → `UserProfile.role` → `role_checker()` chain.

---

## 7. Threat Model & Mitigations

| Threat | Attack Vector | Mitigation | Residual Risk |
|--------|---------------|------------|---------------|
| **OTP interception** | Email compromise, MITM | 30s TTL, max 3 attempts, debug OTP only in dev | Medium |
| **Device cloning** | Steal device_fingerprint | SHA-256 fingerprint, device_id + fingerprint combo | Low |
| **Session hijacking** | JWT theft | Hardware binding (X-Device-ID), token rotation, JTI blacklist | Low |
| **Mass registration** | Scripted OTP flows | Rate limiting (5/min IP), 48h cooldown, IP-bound | Low |
| **Brute force login** | Password guessing | 10/min per-user rate limit, account lock | Low |
| **Rooted device abuse** | Bypass client-side checks | Server-side `is_rooted` validation | None |
| **Firebase Auth rate limit** | Rapid account switching | No server-side visibility — phone SDK blocks 30-60 min | Medium (see below) |
| **Token replay** | Replay captured JWT | JTI blacklist, hardware binding, token rotation | Low |
| **Enumeration** | Determine valid emails | Forgot-password returns same response regardless; 3/min rate limit | Low |
| **Hostel WiFi NAT abuse** | 500 students, 1 IP | Token-hash rate keying (not IP) | None |
| **Admin impersonation** | Compromise admin creds | Firebase ID token + RBAC, audit logging | Low |

### Residual Risk: Firebase Auth Client SDK Rate Limiting

**Problem:** The Firebase Auth client SDK on the phone implements its own abuse detection. Rapid account switching (testing multiple student accounts on one device) triggers a "blocked due to unusual activity" error at the SDK level. The backend has **zero visibility** into this — the request never reaches the server.

**Current status:** No mitigation in place. The block lasts 30-60 minutes and is device-specific.

**Options:**
1. **Short-term:** Use Firebase custom tokens (`signInWithCustomToken`) for testing — bypasses the client SDK rate limiter
2. **Medium-term:** Add a `POST /auth/error-reporting` endpoint for the mobile app to report SDK-level errors
3. **Long-term:** Remove phone-side Firebase Auth dependency, use server-issued custom tokens exclusively

---

## 8. Key Configuration Parameters

| Parameter | Default | File |
|-----------|---------|------|
| `JWT_EXPIRES_IN` | 7200s (2h) | `core/config.py:18` |
| `JWT_REFRESH_EXPIRES_IN` | 604800s (7d) | `core/config.py:19` |
| `OTP_EXPIRY_SECONDS` | 30s | `core/config.py:42` |
| `OTP_LENGTH` | 6 | `core/config.py:41` |
| `QR_TOKEN_EXPIRY_SECONDS` | 60s | `core/config.py:49` |
| `BOARD_TOKEN_EXPIRY_HOURS` | 4h | `core/config.py:46` |
| `device_registration_cooldown_hours` | 48h | Per-tenant in ConfigService |

---

## Data Flow Diagram: Complete Registration

```
MOBILE APP                    BACKEND                          FIREBASE         REDIS
    │                            │                                │               │
    │  POST /login-or-onboard    │                                │               │
    │  {email, password}         │                                │               │
    │ ──────────────────────────▶│                                │               │
    │                            │  Verify password hash          │               │
    │                            │  _ensure_firebase_uid() ──────▶│               │
    │                            │  ←──── created/reused ────────│               │
    │  ←── needs_registration: true                              │               │
    │       firebase_uid, email                                   │               │
    │                            │                                │               │
    │  POST /register/initiate   │                                │               │
    │  {email}                   │                                │               │
    │ ──────────────────────────▶│                                │               │
    │                            │  Generate OTP ───────────────────────────────▶│
    │                            │                                │               │
    │  ←── success              │                                │               │
    │                            │                                │               │
    │  POST /register/verify     │                                │               │
    │  {email, otp}              │                                │               │
    │ ──────────────────────────▶│                                │               │
    │                            │  Verify OTP ◀────────────────────────────────│
    │                            │  (max 3 attempts)              │               │
    │                            │  Set pin_verified_at           │               │
    │  ←── success               │                                │               │
    │                            │                                │               │
    │  Phone signs in via        │                                │               │
    │  Firebase Auth SDK (gets   │                                │               │
    │  ID token)                 │                                │               │
    │                            │                                │               │
    │  POST /register/complete   │                                │               │
    │  {email, password,         │                                │               │
    │   device_info}             │                                │               │
    │  Authorization: Bearer ID  │                                │               │
    │ ──────────────────────────▶│                                │               │
    │                            │  Verify Firebase ID token ────▶│               │
    │                            │  ←──── decoded ──────────────│               │
    │                            │  Validate device fields        │               │
    │                            │  Check is_rooted              │               │
    │                            │  Check device_id uniqueness    │               │
    │                            │  Sync Firebase Auth ──────────▶│               │
    │                            │  (create/update + claims)     │               │
    │                            │  Dual-write to Firestore       │               │
    │                            │  Generate custom token         │               │
    │  ←── custom_token + profile│                                │               │
    │                            │                                │               │
    │  Phone calls                │                                │               │
    │  signInWithCustomToken()   │                                │               │
    │  ── fully authenticated ──▶│                                │               │
```

---

## Dev Tools

| Route | Method | Purpose |
|-------|--------|---------|
| `GET /api/v1/dev` | HTML | Pilot dashboard — OTP watch, check user, reset user |
| `GET /api/v1/dev/user-state?identifier=` | JSON | Fetch full state of a user across all collections |
| `POST /api/v1/dev/reset-user` | JSON | Factory-reset a user to `PENDING_REGISTRATION` |
| `GET /api/v1/dev/otp/events` | JSON | Recent OTP events (polling) |
| `GET /api/v1/dev/otp/stream` | SSE | Real-time OTP event stream |

All routes return 404 if `ENVIRONMENT != "development"`.

## File Reference

| File | Purpose |
|------|---------|
| `backend/app/core/security.py` | JWT, password hashing, auth guard (`get_current_user`), RBAC |
| `backend/app/core/limiter.py` | Rate limiting (token-hash key, IP fallback) |
| `backend/app/core/firebase.py` | Firebase Admin SDK + Firestore AsyncClient init |
| `backend/app/core/redis.py` | Redis async client init |
| `backend/app/core/config.py` | All configuration parameters |
| `backend/app/core/security_headers.py` | HTTP security headers middleware |
| `backend/app/services/auth/auth_service.py` | Login, `_ensure_firebase_uid`, password reset |
| `backend/app/services/auth/registration_service.py` | 3-step registration, device binding, Firebase sync |
| `backend/app/services/auth/otp_service.py` | OTP generation/verification (6-digit, 30s TTL, 3 attempts) |
| `backend/app/services/auth/token_blacklist_service.py` | JTI blacklist + user-level kill switch |
| `backend/app/services/security/security_alert_service.py` | CRITICAL alerts (rooted devices, etc.) |
| `backend/app/services/monitoring/audit_service.py` | Audit event logging |
| `backend/app/repositories/user_repository.py` | Firestore CRUD for `users`, `students` |
| `backend/app/schemas/auth_schema.py` | Request/response schemas |
| `backend/app/api/v1/auth.py` | Route definitions + rate limit decorators |
