# Questions for SmartBoard Team

## 1. Firebase Auth Token Flow — Is It Implemented?
The board previously sent a SHA-256 hash as `X-Board-ID`. All endpoints now require `Authorization: Bearer <Firebase ID Token>`.

**Does the board currently do Firebase Auth sign-in?** (email + password → idToken → refreshToken)
- If **no**: Board needs to add sign-in at boot using `iasb-4208@smartboard.intelliattend.com` credentials, store idToken, refresh hourly.
- If **yes**: Confirm the endpoint we use to exchange credentials — `identitytoolkit.googleapis.com/v1/accounts:signInWithPassword`?

---

## 2. Boot Canary — What Behavior Does the Board Expect?
Canary endpoint: `GET /api/v1/board/time` (returns 200 with `{serverTime}` or 403 `BOARD_NOT_FOUND`)

**What should the board do on:**
- **403 BOARD_NOT_FOUND** → Stay on BootScreen / show "Contact IT" error?
- **200** → Transition to IdleScreen immediately?
- **401** (expired token) → Refresh token and retry?

---

## 3. Heartbeat Interval — 30s or 5 min?
The integration spec (section 7.1) says **every 5 minutes**. The action items doc says **every 30s in Idle mode**.

**Which interval should the backend expect?**
(Currently: no expiry/TTL check on heartbeat — we just update `last_seen_at`.)

---

## 4. Telemetry Payload — Does Our Schema Match?
Current backend model:
```json
{
  "boardId": "IASB-4208",
  "wifiSignalDbm": -45,
  "availableStorageGb": 12.5,
  "appVersion": "5.8.0+1",
  "timestampMs": 1778591421457
}
```

**Are any fields missing or extra?** Does the board send CPU/RAM metrics, screen state, uptime?

---

## 5. `/sync/vault` — Still Needed?
This endpoint syncs offline attendance scans from the board's local Isar vault. The spec doesn't mention it.

**Does the board still use offline queue sync?** If not, we can remove this endpoint.

---

## 6. Timetable — Firestore REST vs Backend Endpoint?
The board currently reads timetable directly from Firestore REST (bypassing the backend). The backend also exposes `GET /api/v1/board/timetable?classroom_id=room_4208`.

**Does the board ever use the backend timetable endpoint, or always Firestore REST?** If always Firestore, we can deprecate the backend endpoint.

---

## 7. Registration Endpoint — Expected Flow?
The spec shows `POST /api/v1/board/register` called by the faculty app. It should:
1. Create Firebase Auth account (email + password)
2. Create `smart_boards` doc
3. Return email + password to faculty app

**Is this the expected flow?** Who initiates registration — faculty app or board itself? What fields does the faculty app send (boardId, classroomId)?

---

## 8. Session Terminate Response Shape
Spec says response should be:
```json
{ "status": "ended", "session_id": "..." }
```

Current backend returns whatever `SessionService().end_session()` produces. It likely returns just `{ "status": "ended" }`.

**Does the board parse the response body on terminate, or only check HTTP 200?** If it reads `session_id`, I'll align the response.

---

## 9. Error Format — Which Structure Does the Board Parse?
Backend sends FastAPI-style error format:
```json
{
  "detail": {
    "error_code": "BOARD_NOT_FOUND",
    "message": "Board not registered in smart_boards collection."
  }
}
```

Spec section 8 shows:
```json
{
  "code": "BOARD_NOT_FOUND",
  "detail": "Human-readable message"
}
```

**Does the board read `detail.error_code` or `code`?** If the board expects flat `{ code, detail }`, I need to update the error middleware.
