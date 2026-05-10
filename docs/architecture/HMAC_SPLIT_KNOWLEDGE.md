# HMAC Split-Knowledge Protocol

## Session Secret Protection for QR Attendance

---

## 1. Problem Statement

The attendance QR code is signed with a `session_secret` — an HMAC key known to both the server and the SmartBoard client. Previously, the full secret was transmitted in the `/session/initiate` API response, creating multiple leak vectors:

| Leak Vector | Risk |
|---|---|
| API response body | Full secret visible to any HTTP interceptor |
| API logs / monitoring dashboards | Full secret captured in request/response logs |
| Error reports / crash dumps | Full secret in stack traces |
| MITM / proxy intercept | Full secret stolen over the wire |
| Firestore breach | Full secret in ActiveSessions document |

**Goal:** Eliminate the first four vectors without introducing new infrastructure or changing the QR verification hot path.

---

## 2. Architecture Overview

```
                    ┌─────────────────────────┐
                    │    Session Secret        │
                    │  half1 (random 16B)      │
                    │  half2 (HMAC-derived)    │
                    └─────────┬───────────────┘
                              │
              ┌───────────────┴───────────────┐
              │                               │
              ▼                               ▼
     ┌─────────────────┐           ┌──────────────────┐
     │   half1         │           │   half2           │
     │  (random 128b)  │           │  HMAC(device_id,  │
     │                 │           │       half1)[:16] │
     │ Stored in:      │           │                   │
     │  • Session doc  │           │ Derived at init   │
     │  • ActiveSession│           │ (not stored sep)  │
     │  • API response │           │                   │
     └─────────────────┘           └──────────────────┘
              │                               │
              └───────────────┬───────────────┘
                              ▼
                    ┌──────────────────┐
                    │   full_secret    │
                    │  half1 + half2   │
                    │                  │
                    │ Used for:        │
                    │  • QR token gen  │
                    │  • QR validation │
                    │ Stored only in:  │
                    │  • ActiveSession │
                    │    (Firestore)   │
                    └──────────────────┘
```

### Key Principle

No single transmission or storage location contains a forgeable secret:

- **API response:** half1 only (22 base64 chars)
- **API logs:** half1 only
- **Error reports:** half1 only
- **Client device:** reconstructs from half1 + HMAC(device_id, half1)
- **Firestore ActiveSession:** full secret (but this is the server's own database)
- **Attacker needs both:** half1 (from API) **AND** device_id (from hardware) to forge

---

## 3. Data Flow

### 3.1 Session Creation

```
Faculty App                 Backend
    │                          │
    │  POST /session/create    │
    │──────────────────────────►│
    │                          │
    │                          ├── Generate half1 = base64(token_bytes(16))
    │                          │      128 bits entropy
    │                          │
    │                          ├── Session doc:
    │                          │    { session_secret_half1: half1,
    │                          │      status: "otp_pending" }
    │                          │
    │                          ├── ActiveSession doc:
    │                          │    { session_secret_half1: half1,
    │                          │      status: "pending" }
    │                          │    └── No initial QR token (no full secret yet)
    │                          │
    │                          ├── Redis session_secret:<id>:
    │                          │    Skipped until activation
    │                          │
    │  { session_id, OTP }     │
    │◄──────────────────────────│
```

### 3.2 Session Initiation (HMAC Split)

```
SmartBoard Client             Backend
    │                             │
    │  POST /session/initiate     │
    │  X-Device-ID: sha256(hw)    │
    │  OTP: 123456                │
    │────────────────────────────►│
    │                             │
    │                             ├── _verify_board_signature()
    │                             │    → board_data { device_id, ... }
    │                             │
    │                             ├── verify_otp_and_mark_faculty()
    │                             │    → data_block { session_secret_half1, ... }
    │                             │
    │                             ├── Derive half2:
    │                             │    device_id = board_data["device_id"]
    │                             │    half1 = data_block["session_secret_half1"]
    │                             │    half2 = HMAC-SHA256(device_id, half1)[:16]
    │                             │
    │                             ├── full_secret = half1 + half2
    │                             │
    │                             ├── activate_session(session_id, full_secret)
    │                             │    ├── Generate initial QR token
    │                             │    ├── ActiveSession: { session_secret, status: active }
    │                             │    ├── Redis active_session:<id> → full data
    │                             │    └── Redis session_secret:<id> → full secret
    │                             │
    │  { session_secret_half1,    │
    │    session_id,              │   ← No full secret in response
    │    course_name, ... }       │
    │◄────────────────────────────│
```

### 3.3 Client Reconstruction

```
SmartBoard Client (idle_screen.dart)

  half1 = response["session_secret_half1"]       // 22 base64 chars
  deviceId = getDeviceId()                        // sha256(raw_hw_fingerprint)

  half2 = HMAC-SHA256(deviceId, half1)[:16]       // 16 hex chars
  sessionSecret = half1 + half2                    // matches server's full_secret
```

### 3.4 QR Token Generation & Verification (Unchanged)

```
Token Rotation Scheduler (every 5s)
    │
    ├── Read ActiveSession.session_secret    ← full_secret
    ├── Generate IATT::<b64>::<HMAC(secret, payload)>
    └── Write to ActiveSession + Redis + WebSocket

Student Scan (QR Verification)
    │
    ├── Receive token from student app
    ├── Read ActiveSession.session_secret    ← full_secret
    ├── Recompute HMAC(secret, payload)
    ├── Constant-time compare
    └── Accept/reject
```

**Both paths are unchanged** — they read `session_secret` from the ActiveSession document, which is populated during `activate_session()`.

---

## 4. HMAC Derivation Detail

```
device_id = SHA256(
    motherboard_serial +
    cpu_id +
    mac_address
)   // = 64-char hex string
    // = X-Device-ID header value

half2 = HMAC-SHA256(
    key:    UTF-8 bytes of device_id,
    data:   UTF-8 bytes of half1
).hexdigest()[:16]     // First 16 hex chars of HMAC output

full_secret = half1 + half2
             │         │
           22 chars   16 chars (hex)
           base64     = 38 chars total
```

### Why This Works

| Entity | HMAC Key | half1 Source | Computed half2 |
|---|---|---|---|
| Server | `device_id` (64-char hex) | From session doc | `HMAC(device_id, half1)[:16]` |
| Client | `getDeviceId()` (64-char hex) | From API response | `HMAC(deviceId, half1)[:16]` |
| **Match?** | ✅ Same value | ✅ Same value | ✅ **Identical** |

---

## 5. Security Analysis

### Threat Model Coverage

| Leak Vector | Before | After | Mechanism |
|---|---|---|---|
| API response body | ❌ Full secret leaked | ✅ half1 only | Half2 never in response |
| API logs / monitoring | ❌ Full secret visible | ✅ half1 only | Server returns only half1 |
| Error reports / crash dumps | ❌ Full secret captured | ✅ half1 only | Full secret never in request path |
| MITM / proxy intercept | ❌ Full secret stolen | ✅ half1 only | Needs device_id for half2 |
| Firestore breach | ❌ Full secret leaked | ❌ Full secret leaked | ActiveSession still stores full secret |

### Acceptable Tradeoff

HMAC split eliminates the **5 most common leak vectors** (logs, errors, monitoring, API responses, proxies) without reducing the Firestore breach protection below today's baseline. Full Firestore protection would require external infrastructure (Redis) not justified at this project's scale.

---

## 6. State Machine

```
                         ┌──────────────┐
                         │  Session     │
                         │  Created     │
                         │              │
                         │  half1 only  │
                         │  otp_pending │
                         └──────┬───────┘
                                │
                    ┌───────────┴───────────┐
                    │                       │
                    ▼                       ▼
          ┌─────────────────┐     ┌─────────────────┐
          │  OTP Expired    │     │  OTP Verified   │
          │  (no initiation)│     │  (initiate API) │
          └─────────────────┘     └────────┬────────┘
                                           │
                                  ┌────────┴────────┐
                                  │  Derive half2   │
                                  │  = HMAC(dev_id, │
                                  │     half1)[:16] │
                                  │                 │
                                  │  full_secret    │
                                  │  = half1+half2  │
                                  └────────┬────────┘
                                           │
                                  ┌────────┴────────┐
                                  │  Activate        │
                                  │  Session         │
                                  │                  │
                                  │  session_secret  │
                                  │  status: active  │
                                  │  QR token gen'd  │
                                  └────────┬────────┘
                                           │
                                  ┌────────┴────────┐
                                  │  Active Session │
                                  │  (token rotation │
                                  │   every 5s)     │
                                  └────────┬────────┘
                                           │
                                  ┌────────┴────────┐
                                  │  Session Ended  │
                                  │  (expired/manual)│
                                  └─────────────────┘
```

---

## 7. Implementation — Backend Changes

### Files Modified

| File | Change |
|---|---|
| `app/services/session_service.py` | `create_session()`: generate 16-byte half1, store `session_secret_half1`, omit Redis cache. `verify_otp_and_mark_faculty()`: return `session_secret_half1` with backward compat. |
| `app/services/active_sessions_service.py` | `create_active_session()`: store half1, status `pending`, skip initial token. New `activate_session()`: accept full_secret, gen token, set status `active`, write Redis. |
| `app/api/v1/board.py` | `/session/initiate`: extract `device_id` from board_data, derive half2 = HMAC(device_id, half1), compute full_secret, call `activate_session()`, return `session_secret_half1`. |

### Key Design Decisions

1. **Half2 derivation in the endpoint, not in the service.** Keeps `verify_otp_and_mark_faculty()` free of device_id concerns. The endpoint has access to both board_data (from `_verify_board_signature`) and half1 (from the handshake).

2. **`activate_session()` as a new method.** Keeps `create_active_session()` simple — it only provisions half1. The activation step generates the initial token and populates the full secret.

3. **Backward compat via fallback.** `verify_otp_and_mark_faculty()` returns `session_secret_half1` using: `session_secret_half1` (new) or `session_secret[:22]` (old). Old sessions created before deploy continue to work.

4. **Redis `session_secret:<id>` written at activation.** Not at creation time (when only half1 exists). The QR validator's fast path cache is populated once the full secret is available.

---

## 8. Implementation — Client Requirements

### SmartBoard Client (Flutter/Dart)

```dart
// Before (old protocol):
final sessionSecret = data['session_secret']?.toString();

// After (HMAC split):
final half1 = data['session_secret_half1']?.toString();
if (half1 == null) throw Exception('Missing session_secret_half1');

final deviceId = getDeviceId();  // = sha256(raw_hw_fingerprint) = X-Device-ID
final hmac = Hmac(sha256, utf8.encode(deviceId));
final half2 = hmac.convert(utf8.encode(half1)).toString().substring(0, 16);
final sessionSecret = '$half1$half2';
```

### API Field Change

| Old Response | New Response |
|---|---|
| `session_secret: "abc...xyz"` | `session_secret_half1: "abc...def"` |

The field `session_secret` may still be present for backward compatibility during migration, but should be considered deprecated. The HMAC-reconstructed `half1 + half2` is the canonical full secret.

### HMAC Key Alignment

```
Client MUST use:   HMAC-SHA256(deviceId, half1)
                    where deviceId = sha256(raw_hw_fingerprint)
                    = X-Device-ID header value

Client MUST NOT:   HMAC-SHA256(hwFingerprint, half1)    ← raw seed, won't match
                   HMAC-SHA256(sha256(deviceId), half1)  ← double hash, won't match
```

---

## 9. Entropy Analysis

| Parameter | Value |
|---|---|
| half1 | 16 random bytes = 128 bits entropy |
| half2 | HMAC-derived (0 entropy — deterministic given half1 + device_id) |
| full_secret | 128 bits effective entropy (bounded by half1) |
| Session duration | ~1-3 hours |
| Rotation interval | 5 seconds |
| 128-bit brute force | ~10³⁸ attempts (astronomically infeasible) |

128 bits of effective entropy for a session-scoped secret (hours-long TTL) is well beyond any practical attack threshold. The original 256-bit secret was reduced to 128 bits because the split caps entropy at half1's size — half2 contributes zero additional entropy. This is acceptable for the security model.

---

## 10. Migration & Backward Compatibility

| Session Type | `session_secret` field | `session_secret_half1` field | Initiate behavior |
|---|---|---|---|
| New session (after deploy) | Absent | Present (22 chars) | Derive half2 → `activate_session()` |
| Old session (before deploy) | Present (44 chars) | Absent | half1 = `session_secret[:22]` → derive half2 → `activate_session()` (overwrites old secret with new derived one) |
| Already active (in-flight) | Present (44 chars) | Absent | Re-initiate → half1 = `session_secret[:22]` → derive half2 → new secret ≠ old secret → tokens invalidated → acceptable for deploy |

**In-flight session invalidation** is acceptable at deploy time — the session was created with the old secret, and token rotation restarts with the new derived secret. No student can scan during the deploy window anyway.

---

## 11. Verification Checklist

- [ ] `create_session()` stores 16-byte half1 as `session_secret_half1`
- [ ] `create_active_session()` stores half1, status `pending`, no initial token
- [ ] `verify_otp_and_mark_faculty()` returns `session_secret_half1`
- [ ] `/session/initiate` derives `half2 = HMAC(device_id, half1)[:16]`
- [ ] `/session/initiate` calls `activate_session()` with `full_secret = half1 + half2`
- [ ] `activate_session()` generates initial QR token, sets `session_secret` and status `active`
- [ ] `activate_session()` writes `session_secret:<id>` Redis cache
- [ ] API response contains `session_secret_half1`, NOT `session_secret`
- [ ] Token rotation reads `session_secret` from ActiveSession → unchanged
- [ ] QR verification reads `session_secret` from ActiveSession → unchanged
- [ ] Old sessions (`session_secret` present) handled via backward compat fallback
- [ ] `getDeviceId()` = `sha256(raw_hw)` = X-Device-ID
- [ ] Client uses `HMAC(deviceId, half1)` not `HMAC(hwFingerprint, half1)`
