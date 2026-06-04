# Technical Advisory: Swipe-to-Scan Reliability — Server Fix + Mobile Changes Required

This advisory addresses the root cause of intermittent "Swipe to Scan" failures and outlines the server-side fix + required mobile-side changes to guarantee reliable session activation.

---

## 1. Root Cause Summary

The swipe-to-scan failure was caused by **two independent bugs** — one on the server, one on the mobile app — that compounded each other:

| Layer | Bug | Impact |
|-------|-----|--------|
| **Server** (FIXED) | `status=active` Firestore write was in a fire-and-forget background task with no retry | If the task failed silently, status never became `active` — student never saw swipe-to-scan |
| **Mobile** (NEEDS FIX) | SSE is the primary session detection mechanism. Firestore listener is skipped when SSE is connected. | Redis pub/sub (SSE source) is fire-and-forget. One missed `session_activated` event = permanent failure |

---

## 2. Server-Side Changes (Deployed v7.6)

### A. Phase 2 Activation is Now Synchronous

Before (broken):
```
activate_session() → _mark_otp_verified() → dispatch background task → return OK
                                             └── Firestore status=active (may fail silently)
                                             └── Redis publish session_activated (may fail silently)
```

After (fixed):
```
activate_session() → _mark_otp_verified() → SYNC Firestore status=active ← 3 retries
                                          → SYNC Redis publish session_activated
                                          → dispatch background (non-critical only)
                                          → return OK
```

**Guarantees:**
- Firestore `status=active` is written with 3 retries (exponential backoff 0.1s / 0.2s / 0.3s)
- If all retries fail, `activate_session()` returns HTTP 500 — SmartBoard knows it failed
- Redis `session_activated` event is published synchronously after Firestore confirms
- Only non-critical tasks (faculty presence audit, WebSocket) remain in background

### B. No Premature Student Events in Phase 1

Phase 1 (faculty swipes Start) no longer publishes any event to the `student:events` Redis channel. Students are never notified until OTP is verified.

### C. Student REST Endpoints Tightened

| Endpoint | Before | After |
|----------|--------|-------|
| `GET /student/active-session` | Returns `active` + `igniting` | Returns `active` only |
| `GET /student/session/stream` (SSE) | Polls Firestore for `igniting` + `active` | Polls for `active` only |

---

## 3. Mobile Changes Required (CRITICAL)

### A. Flip Detection Priority: Firestore-First, SSE-Secondary

The current architecture in `dashboard_controller.dart:567-574` skips the Firestore listener entirely when SSE is connected:

```dart
if (sseConnected) {
  debugPrint("SSE connected — skipping Firestore listener");
  return; // SSE is primary
}
```

**This is the primary reliability risk.** SSE uses Redis pub/sub which is fire-and-forget — if the mobile app's SSE connection drops for even 1 second and the `session_activated` event is published during that window, the event is lost forever. The Firestore listener would have caught it on reconnect, but it was never attached.

**Required change — run both in parallel:**

```dart
// PRIMARY: Firestore snapshot listener (always active, resilient)
_sessionsSub = _repository.watchActiveSessions(...).listen((session) {
  if (session.status == 'active') {
    _enableSwipeToScan();
  }
});

// SECONDARY: SSE for lower latency (additional, never exclusive)
if (sseConnected) {
  _sseStream.listen((event) {
    // Firestore listener already handles this — SSE is bonus speed
  });
}
```

### B. Keep `session_created` vs `session_activated` Differentiation

The current handling in `session_event_service.dart:68` is **correct**. No change needed:

- `session_created` → status `igniting` → **ignored by swipe UI** ✓
- `session_activated` → status `active` → **enables swipe** ✓

### C. Firestore Query: Change `whereIn` to `where` (Recommended)

Current (`attendance_repository.dart:155-164`):
```dart
.where('status', whereIn: ['active', 'igniting'])
```

Recommended:
```dart
.where('status', isEqualTo: 'active')
```

**Reason:** The mobile app already ignores `igniting` in UI logic. Keeping it in the query adds unnecessary document deliveries on Firestore reconnect (every `igniting` session must be fetched and discarded). The server never sets initial state to `active` — it transitions from `igniting` → `active` — so the Firestore listener will correctly receive the state when it changes.

### D. Refactor Offline Scanning — Separate UI Path from Online Swipe

The `_offlineFallbackAvailable` flag (`dashboard_controller.dart:245-250`) serves a **real purpose**: without it, a student who is offline when the session activates can never discover that a session exists, and thus can never scan. The timetable is their only hint.

However, the current implementation is risky because it uses a **shared flag** that could accidentally enable the online swipe-to-scan UI. The fix is not removal — it's a **domain separation**.

#### Required Changes

**1. Cache last-known session state locally**

When the Firestore listener delivers `status=active`, persist it to local storage:
```dart
// When active session received:
await localCache.set('last_active_session', {
  'session_id': session.id,
  'subject_id': session.subjectId,
  'geofence': session.geofence,
  'cached_at': DateTime.now().toIso8601String(),
});
```

Use this cache as the **primary offline source of truth** — it represents an actual server-confirmed session, unlike the timetable timer.

**2. Split offline entry point from online swipe-to-scan**

The current `_offlineFallbackAvailable` is a single boolean that lives in the same controller as the online swipe. Refactor so that:

| Path | Trigger | State Machine | UI Element |
|------|---------|---------------|------------|
| **Online** | Firestore `status=active` OR SSE `session_activated` | `SessionIgnitionState.active` | Swipe-to-scan slider (same as today) |
| **Offline** | Cached session exists AND timetable suggests class is running | Separate `OfflineSessionState` | Explicit button: "Scan Offline & Upload Later" |

The offline button must be:
- Visually distinct from the swipe-to-scan slider
- Clearly labeled so the student knows they're scanning without live verification
- Gated by: cached session data exists **AND** no network available

**3. Timetable timer is last resort**

The 60s timer (`_offlineFallbackAvailable = true`) should only enable **offline scan**, never the online swipe. Chain:

```
No cached session AND no network AND timetable timer elapsed
  → Show "Offline Scan (Timetable Guess)" button
  → Student taps → scans QR → attendance queued for upload
  → Server validates on upload (may reject if no real session exists)
```

**State machine summary:**

```
                    ┌─ Firestore/SSE active ──→ Online Swipe-to-Scan ──→ Normal scan
                    │
Incoming session ───┤
                    │                              ┌─ Cached active ──→ Offline Scan button
                    └─ No network / missed event ──┤
                                                   └─ Timer + timetable ──→ Offline Scan (Guess) button
```

#### Why This is Better

| Aspect | Current (`_offlineFallbackAvailable`) | Proposed (Separate Paths) |
|--------|---------------------------------------|---------------------------|
| Online swipe risk | Shared flag could enable swipe without OTP | Impossible — different state machine, different UI widget |
| Offline reliability | Timer-based guess only | Cached session state + timer backup |
| User clarity | Student sees same swipe but scans offline without knowing | Explicit "Offline Scan" label informs the student |
| Server validation | Offline upload processed same as online | Can distinguish offline scans and apply stricter trust checks |

---

## 4. Expected Flow (After Both Fixes)

```
Faculty taps "Start" → Phase 1 → Firestore status = igniting (mobile ignores)
                                      ↓
Faculty enters OTP on SmartBoard → Phase 2
                                      ↓
Server: sync Firestore status=active (3 retries if needed)
Server: sync Redis publish session_activated
                                      ↓
Mobile Firestore listener fires → status == 'active' → enable swipe-to-scan
Mobile SSE also fires (speed bonus, but Firestore already handled it)
```

**Reliability guarantee:** If OTP is correct, `status=active` is written to Firestore before the SmartBoard gets a success response. The mobile Firestore listener will always receive this update — even across disconnects, app restarts, or network changes.

---

## 5. Summary of Required Actions

| # | Action | File (Mobile) | Priority |
|---|--------|---------------|----------|
| 1 | **Firestore-first**: Always attach Firestore listener. SSE is secondary. | `dashboard_controller.dart` | **CRITICAL** |
| 2 | **Refactor offline scanning**: Separate state machine + UI for offline vs online. Cache last active session locally. | `dashboard_controller.dart`, `local_cache` | **High** |
| 3 | **Tighten Firestore query**: `whereIn: ['active', 'igniting']` → `== 'active'` | `attendance_repository.dart` | Low |

---

**Status**: Server v7.6 deployed. Mobile fixes required for 100% swipe-to-scan reliability.
**Urgency**: High (Fixes intermittent swipe-to-scan failure)
**Contact**: Backend team for any questions on server changes
