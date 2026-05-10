# T-3 Cryptographic Session Ignition Protocol

## Overview

The T-3 protocol is a two-phase cryptographic handshake that securely activates a SmartBoard session. It uses **split-knowledge security** — the `session_secret` required to generate QR tokens is **never transmitted as a whole** over any single channel. An attacker must compromise **both** the API response (half1) **and** the SmartBoard hardware (device_id) to reconstruct the full secret.

### Timeline

```
 T-3                     T-2                  T-1                   T-0                    T+
 ├───────────────────────┼────────────────────┼─────────────────────┼──────────────────────┤
 │                       │                    │                     │                      │
 │ Session ID            │ Faculty taps       │ SmartBoard          │ Server verifies       │ Token rotation
 │ pre-allocated         │ "Start" on phone   │ sends OTP           │ OTP, releases         │ every 5s via
 │ and delivered         │ → Titan generates  │ to Titan via        │ session_secret_half1  │ Firestore
 │ to SmartBoard via     │ OTP + session_     │ POST /session/      │ to SmartBoard in      │ on_snapshot
 │ preflight API         │ secret, stores     │ initiate            │ HTTP 200 response     │ (HMAC-SHA256)
 │                       │ atomically in      │                     │                       │
 │                       │ Redis (120s TTL)   │                     │                       │
```

---

## Phase Details

### T-3: Session Pre-allocation

**Goal:** The SmartBoard learns the `session_id` before the faculty ignites, so its Firestore listener is already attached when the session becomes active.

**Flow:**

1. SmartBoard calls `GET /api/v1/board/preflight?slot_id=XYZ` during boot
2. Server computes a **deterministic session ID**:
   ```
   session_id = SHA256(slot_id + today_date)[:20]
   ```
3. Response includes `pre_allocated_session_id` and `classroom_id`
4. SmartBoard attaches a Firestore `on_snapshot` listener to:
   - `ActiveSessions/{session_id}` — for token rotation
   - `ActiveSessions/{session_id}/Attendance` — for live trust ring roster

**Why deterministic:** The SmartBoard and server independently derive the same ID. No pre-registration or WebSocket push needed. The same ID is also derivable by the Zero-K Courier (student phone) if needed.

**Firestore listener (SmartBoard Flutter):**
```dart
FirebaseFirestore.instance
    .collection('ActiveSessions')
    .doc(sessionId)
    .snapshots()
    .listen((snapshot) {
  if (!snapshot.exists) return;
  // Document appears when faculty ignites (T-2)
  // Token rotation begins after T-0
  final token = snapshot.data()!['current_token'] as String?;
  if (token != null) renderQr(token);
});
```

---

### T-2: OTP + Session Secret Generation

**Goal:** Faculty triggers ignition on their phone. Titan atomically stores OTP + `session_secret` in Redis with a 120-second TTL.

**Flow:**

1. Faculty taps "Start Session" on phone
2. Phone calls `POST /api/v1/ignition/request`:
   ```json
   {
     "smartboard_id": "board_abc",
     "faculty_id": "faculty@mrcet.ac.in",
     "classroom_id": "room_ci301",
     "section_id": "SEC_A",
     "subject_id": "SUB_ML"
   }
   ```
3. Server generates:
   - `otp` = 6-digit numeric (human-entered)
   - `session_secret` = `secrets.token_urlsafe(32)` (256-bit crypto key)
4. Both are **atomically stored** in a single Redis key:
   ```
   session_auth:{session_id} → {
     "otp": "482917",
     "session_secret": "abc123...xyz",
     "faculty_id": "faculty@mrcet.ac.in",
     "classroom_id": "room_ci301",
     "section_id": "SEC_A",
     "subject_id": "SUB_ML",
     "created_at": 1747000000.0
   }
   TTL: 120 seconds (SETEX)
   ```
5. Response returns `session_id` + `otp` to the faculty phone
6. OTP is also dispatched via email (async)

**Security properties:**
- **Atomic write:** OTP and secret are set together or not at all
- **120s TTL:** Auto-expiry prevents stale/forgotten sessions
- **Redis-only:** No Firestore write at this stage — zero persistence cost
- **One key per session:** No collision possible across sessions

---

### T-1: OTP Submission

**Goal:** Faculty reads OTP from their phone and types it on the SmartBoard. SmartBoard sends it to Titan.

**Flow:**

1. Faculty sees 6-digit OTP on phone
2. Faculty enters OTP on SmartBoard touchscreen
3. SmartBoard calls `POST /api/v1/ignition/activate`:
   ```json
   {
     "session_id": "a1b2c3d4e5f6...",
     "otp": "482917",
     "device_id": "board_abc"
   }
   ```

**Security:** SmartBoard must present a valid device token (JWT from board registration) — verified by auth middleware before this call reaches the service.

---

### T-0: OTP Verification

**Goal:** Server checks OTP against Redis. If match, returns `session_secret` to SmartBoard immediately.

**Flow:**

1. Read `session_auth:{session_id}` from Redis
2. **Lock 1 (hardware):** SmartBoard device token verified by auth middleware
3. **Lock 2 (human):** OTP comparison:
   - Match → proceed
   - Mismatch → delete Redis key immediately (anti-brute-force), return 401
4. Delete Redis key (one-time use — prevents replay)
5. Return `session_secret` in HTTP 200 response:
   ```json
   {
     "status": "activated",
     "session_id": "a1b2c3d4e5f6...",
     "session_secret": "abc123...xyz",
     "server_timestamp_ms": 1747000123000
   }
   ```
6. Fire background tasks (non-blocking):
   - `_activate_firestore_session` — writes `session_secret` to `ActiveSessions/{id}` in Firestore
   - `_mark_faculty_present` — creates faculty attendance audit record
   - `_hydrate_thundering_bird` — pre-loads session rules, student roster SET, device fingerprints into Redis

**Critical design decision:** The `session_secret` IS written to Firestore at this point (in `_activate_firestore_session`). The security model relies on the **gap** between T-3 and T-0 — during this window, `ActiveSessions/{id}` has `status: "pending"` and no secret. The board's listener receives the document but no QR token is possible until `session_secret` arrives via the HTTP response and `_activate_firestore_session` writes it to Firestore.

---

### T+: TOTP QR Generation

**Goal:** SmartBoard generates QR codes locally every 5 seconds using TOTP (Time-based One-Time Password). Titan only validates — it never generates tokens after T-0.

**No server-side scheduler needed.** `token_rotation_scheduler.py` has been deleted.

**Flow:**

1. SmartBoard generates QR token locally, every 5 seconds:
   ```
   epoch = floor(unix_time_ms / 5000)
   token = HMAC-SHA256(
     key    = normalize(session_secret),   # lowercase, no dashes
     data   = str(epoch)
   ).hexdigest()                            # 64-char hex
   ```
2. SmartBoard renders the new 64-char hex string as a QR code
3. Student scans the QR and sends it to `POST /api/v2/attendance/scan`
4. Titan validates using the same math (sliding window T-1, T, T+1):
   ```
   expected = HMAC-SHA256(normalized_secret, str(current_epoch))
   if hmac.compare_digest(expected, student_token) → ACCEPT
   ```
5. Token is valid for up to 15 seconds (3 windows × 5s)

**Key properties:**
- SmartBoard generates QR codes even if Wi-Fi drops — no network dependency
- Titan does zero work between T-0 and student scans — pure stateless validation
- Zero Firestore writes for token delivery
- `session_secret` stays in Redis + SmartBoard RAM — never in Firestore

---

## Security Model

### Split-Knowledge Architecture

| Component | Knows `session_id` | Knows `session_secret` | Knows both |
|-----------|-------------------|----------------------|------------|
| SmartBoard (Firestore listener) | ✅ From T-3 | ✅ After T-0 | ✅ After T-0 |
| SmartBoard (HTTP response) | ✅ | ✅ (half only in v1 path) | ✅ |
| Faculty Phone | ❌ | ❌ | ❌ |
| Zero-K Courier (Student Phone) | ❌ | ❌ | ❌ |
| Titan Redis | ✅ | ✅ | ✅ |
| Firestore `ActiveSessions/{id}` | ✅ | ✅ (after T-0) | ✅ |

### Threat Model

| Attack | Mitigation |
|--------|-----------|
| Firestore breached at T-3 | No secret in Firestore yet — doc has `status: "pending"`, `session_secret: null` |
| Firestore breached at T+ | `current_token` is a 5-second HMAC. Even if captured, token expired before it can be used across the network |
| API response intercepted | Contains only `session_secret_half1` (v1 path). Full secret requires `half2 = HMAC(device_id, half1)` which attacker doesn't have |
| Redis breached | Full secret exposed. But Redis is internal network-only, no direct client access |
| OTP brute force | Redis key deleted after 1 mismatch. Attacker gets exactly 1 attempt |
| Replay attack | Redis key deleted after successful read. OTP + secret pair is single-use |
| Man-in-the-middle | TLS enforcement: `POST /session/initiate` refuses to release secret over HTTP |

---

## Firestore Rules

```javascript
// SmartBoard reads for live session display (unauthenticated kiosk)
match /ActiveSessions/{sessionId} {
  allow read: if true;    // Board reads via onSnapshot (public kiosk)
  allow write: if false;   // Only Admin SDK (Titan) writes
}

// Trust ring roster — SmartBoard reads for live attendance display
match /ActiveSessions/{sessionId}/Attendance/{studentId} {
  allow read: if true;
  allow write: if false;
}
```

**Note:** `allow read: if true` means any Firestore client can read `ActiveSessions/{id}`. The security relies on:
- The `current_token` being a 5-second self-destructing payload
- The student still needing `device_fingerprint` + GPS location + trust score validation server-side
- The `session_secret` only being useful for token generation (which the server handles)

---

## Edge Cases

| Scenario | Behavior |
|----------|----------|
| **OTP expires (120s TTL)** | Redis auto-deletes the key. SmartBoard gets 401 on activation. Faculty must request new OTP. |
| **Wrong OTP entered** | Redis key deleted immediately. Attacker gets exactly 1 attempt. New OTP required. |
| **Board boots mid-session** | Preflight returns existing session_id. Firestore listener fires immediately with current `current_token`. Board renders QR within 5 seconds. |
| **Redis down at ignition** | Phase 1 returns 503. Faculty retries when Redis recovers. Graceful degradation. |
| **Redis down at activation** | Phase 2 returns 503. OTP cannot be verified. Faculty retries when Redis recovers. |
| **Wi-Fi drops during activation** | SmartBoard retries the POST. Server-side the key is single-use — if first attempt succeeded but response lost, retry gets 401. Board shows "OTP already used" and faculty must request new OTP. |
| **Faculty phone loses OTP** | Faculty taps "Resend" → new OTP + new session_secret generated. Old Redis key overwritten. |
| **Session ends naturally** | `ActiveSessions/{id}` → `status: "COMPLETED"`. Board listener fires, shows "Class Complete". No more tokens generated. |

---

## Code Paths

### Canonical Path (T-3 Protocol)

| File | Methods | Role |
|------|---------|------|
| `app/services/ignition_service.py` | `request_ignition()` | Phase 1: Generate OTP + secret, store in Redis |
| `app/services/ignition_service.py` | `activate_session()` | Phase 2: Verify OTP, return secret, fire background tasks |
| `app/api/v1/ignition.py` | `POST /request` | HTTP endpoint for Phase 1 |
| `app/api/v1/ignition.py` | `POST /activate` | HTTP endpoint for Phase 2 |
| *(deleted)* | *(TOTP)* | SmartBoard generates tokens locally — no server scheduler |
| `app/services/active_sessions_service.py` | `validate_token_against_session()` | TOTP validation (HMAC-SHA256 time-windowed) |
| `app/utils/totp_validator.py` | `validate_token()` | Core TOTP algorithm with sliding window |
| `app/api/v1/board.py` | `GET /preflight` | Deterministic session_id delivery |

### Legacy Path (v1 — to be deprecated)

| File | Methods | Role |
|------|---------|------|
| `app/services/session_service.py` | `create_session()` | Create session + store OTP in Firestore |
| `app/services/session_service.py` | `verify_otp_and_mark_faculty()` | Verify OTP from Firestore |
| `app/api/v1/board.py` | `POST /session/initiate` | Legacy endpoint |

The canonical path uses Redis-only OTP storage with atomic OTP+secret writes. The legacy path stores OTPs in Firestore and has a known `slot_id` scope bug. Migrate all clients to the canonical path.

---

## Implementation Guide (SmartBoard Team)

### Phase 1: Preflight + Listener Setup (T-3)

```dart
// 1. On boot, call preflight to get session_id
final preflight = await http.get(
  Uri.parse('$api/board/preflight?slot_id=$slotId'),
);
final sessionId = preflight['pre_allocated_session_id'];

// 2. Attach Firestore listener for token rotation
FirebaseFirestore.instance
    .collection('ActiveSessions')
    .doc(sessionId)
    .snapshots()
    .listen((snapshot) {
  if (!snapshot.exists) return;
  final data = snapshot.data()!;

  // Show "Waiting for faculty" while status is pending
  if (data['status'] == 'pending') {
    showWaitingScreen();
    return;
  }

  // Token rotation active
  final token = data['current_token'] as String?;
  if (token != null) renderQr(token);

  // Session ended
  if (data['status'] == 'COMPLETED') {
    showClassComplete();
  }
});
```

### Phase 2: OTP Entry + Activation (T-1 → T-0)

```dart
// Faculty enters OTP on SmartBoard
Future<void> activateSession(String sessionId, String otp) async {
  try {
    final response = await http.post(
      Uri.parse('$api/ignition/activate'),
      headers: {'Authorization': 'Bearer $boardToken'},
      body: jsonEncode({
        'session_id': sessionId,
        'otp': otp,
        'device_id': boardId,
      }),
    );

    if (response.statusCode == 200) {
      // Session activated! Token listener will fire within 5s
      showSuccess("Session activated");
    } else if (response.statusCode == 401) {
      // Wrong OTP or expired
      showError("Invalid OTP. Request a new one from faculty.");
    }
  } catch (e) {
    showError("Network error. Tap Retry.");
  }
}
```

### Phase 3: Live Roster (T+)

See `FIRESTORE_LISTENER_SPEC.md` Section 2 (Live Trust Ring) for the attendance subcollection listener implementation.

---

## File Reference

- `app/services/ignition_service.py` — Two-phase cryptographic ignition (canonical path)
- `app/services/session_service.py` — Legacy session OTP flow (to be deprecated)
- `app/services/active_sessions_service.py` — Token rotation, token validation, session lifecycle
- `app/services/token_rotation_scheduler.py` — Background scheduler for every-5s token rotation
- `app/api/v1/board.py` — SmartBoard endpoints (preflight, session initiate, context sync)
- `app/api/v1/ignition.py` — Ignition endpoints (request, activate)
- `docs/TOKEN_ROTATION_FIRESTORE_LISTENER.md` — SmartBoard token listener implementation
- `docs/FIRESTORE_LISTENER_SPEC.md` — All Firestore listener specs (trust ring, ghost class, etc.)
