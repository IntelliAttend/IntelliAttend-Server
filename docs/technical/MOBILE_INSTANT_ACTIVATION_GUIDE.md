# Mobile Integration Guide: OTP-Gated Session Activation (v7.6)

## 1. Overview
Students see **Swipe to Scan** ONLY after the faculty member's OTP has been verified on the SmartBoard. The intermediate `igniting` status is an internal server state — the mobile app must never react to it. This guarantees that students only scan when the SmartBoard is fully operational and cryptographically bound.

## 2. State Lifecycle

| Firestore `status` | Mobile UI Action | Trigger Event |
| :--- | :--- | :--- |
| `pending` | Display Timetable | Default state. |
| `igniting` | **No action** (internal server state) | Faculty taps "Start Session". |
| `active` | **Show "Swipe to Scan" Slider** | SmartBoard confirms OTP (Phase 2 completes). |
| `ended` | Show Success/Summary | Session closed or timed out. |

## 3. Implementation Details

### A. The Firestore Listener (Student App)
The student app must maintain a real-time Snapshot Listener on the `sessions` collection.

**Filter (MUST match `status == "active"` exactly):**
```dart
FirebaseFirestore.instance
  .collection('sessions')
  .where('section_id', '==', userSectionId)
  .where('status', '==', 'active')
  .limit(1)
  .snapshots();
```

**UI Logic:**
- If the stream emits a document with `status == "active"`, **enable the "Swipe to Scan" slider.**
- The `geofence` data (lat, lng, radius) is guaranteed to be present in every `active` document.

### B. The Faculty Workflow
1. Faculty taps "Start Session" → Phase 1: OTP generated, Firestore status = `igniting` (students ignore this).
2. Faculty enters OTP on SmartBoard → Phase 2: Server verifies OTP, updates Firestore to `status = "active"` **synchronously**.
3. Only after the Firestore write confirms does the server return success to the SmartBoard.
4. Students' Firestore listener fires → Swipe to Scan appears.

### C. Cryptographic Readiness
The server hydrates Redis during Phase 1 so Gate B (Attendance Verification) is ready. However, students are NOT notified until Phase 2 confirms OTP validity.

## 4. Reliability Guarantees
- The Firestore `status = "active"` update uses **3 retries with exponential backoff** before failing the request.
- If the update fails after all retries, the SmartBoard receives a `500` error — it does NOT silently succeed.
- The Redis `session_activated` event for SSE subscribers is published synchronously after the Firestore write.

## 5. Mobile Team FAQ
**Q: Should we listen for `igniting` as a fallback?**
**A:** No. Never react to `igniting`. The server may write `igniting` before OTP verification, but students must only see Swipe to Scan after `active`.

**Q: What if the Firestore listener misses the `active` update?**
**A:** Fall back to the SSE endpoint (`GET /student/session/stream`) or the REST endpoint (`GET /student/active-session`). Both only return `active` sessions.

---

*Date: June 2, 2026*
*Version: 7.6 (OTP-Gated Activation)*
