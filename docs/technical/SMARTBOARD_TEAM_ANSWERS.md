# SmartBoard Team Questions — Backend Responses

## Answers to Your Answers

### Q1: Firebase Auth Token Flow
**Noted.** The board has the token flow implemented. The current behavior (cached token → IdleScreen, no cached token → re-auth form) works but means the board can't auto-recover after token expiry without user interaction.

**Backend suggestion (optional):** If you want auto-sign-in at boot, the email is deterministic: `{boardId}@smartboard.intelliattend.com`. The password would need to be stored securely (DPAPI/Keychain). Not blocking — your current flow works.

### Q2: Boot Canary — `/ready` is Live
**✅ `GET /api/v1/board/ready` is now live.** Same behavior as `/time`:
- `200` → board IS in `smart_boards` collection → can transition to IdleScreen
- `403 BOARD_NOT_FOUND` → board NOT registered → stay on BootScreen
- `401` → token expired → refresh and retry

Response:
```json
{
  "status": "registered",
  "board_id": "IASB-4208"
}
```

### Q3: Heartbeat — 5 min Confirmed
**✅ Matches backend.** No changes needed. First beat at 30s (settling delay), then every 5 minutes.

### Q4: Telemetry Field Names
**✅ Fixed.** Backend model now matches what the board sends exactly:
```python
class TelemetryRequest(BaseModel):
    boardId: str
    wifi_signal_dbm: int | None = None
    available_storage_gb: float | None = None
    app_version: str
    timestamp_ms: int | None = None
```

### Q5: Sync/Vault — Kept
**✅ Still in place** with full auth on `POST /api/v1/board/sync/vault`.

### Q6: Timetable — Noted
**✅** The backend endpoint `GET /api/v1/board/timetable` still exists (no auth, doesn't hurt), but the board should continue using Firestore REST directly.

### Q7: Registration Flow
**Acknowledged.** The current flow is board-driven via `/api/v1/device/register/*`. The `smart_boards` doc for IASB-4208 already exists (pre-provisioned) with the email `iasb-4208@smartboard.intelliattend.com`. No changes needed for v5.8.

### Q8: Session Terminate — Fire-and-Forget
**✅ Noted.** Response body not parsed. Backend returns `200` on success. No changes needed.

### Q9: Error Format — Updated
**✅ Board-facing errors now use flat string format:**
```json
{
  "detail": "BOARD_NOT_FOUND: Board not registered in smart_boards collection."
}
```
This is what your `_apiError()` and `SecurityInterceptor` parse most naturally.

---

## Backend Endpoints — Final Reference

| Method | Endpoint | Auth | Purpose |
|--------|----------|------|---------|
| `GET` | `/api/v1/board/ready` | **Required** | Boot canary — 200/403 check |
| `GET` | `/api/v1/board/time` | **Required** | Clock sync |
| `POST` | `/api/v1/board/heartbeat` | **Required** | Every 5 min health report |
| `POST` | `/api/v1/board/telemetry` | **Required** | On-boot hardware metrics |
| `GET` | `/api/v1/board/preflight?slot_id=...` | **Required** | Pre-allocate session ID |
| `POST` | `/api/v1/board/session/initiate` | **Required** | Activate with OTP |
| `POST` | `/api/v1/board/session/terminate` | **Required** | End session |
| `POST` | `/api/v1/board/session/attendance/record-live` | **Required** | Record student scan |
| `POST` | `/api/v1/board/sync/vault` | **Required** | Offline queue flush |
| `GET` | `/api/v1/board/timetable?classroom_id=...` | None | Timetable mirror (board uses Firestore) |

## Error Codes the Board Should Handle

| HTTP | `detail` string | Meaning |
|------|----------------|---------|
| 401 | `MISSING_BOARD_ID: ...` | Token lacks email claim |
| 401 | `ACCOUNT_DELETED: ...` | Firebase Auth account removed |
| 401 | `AUTH_FAILED: ...` | Invalid/expired token |
| 403 | `BOARD_NOT_FOUND: ...` | Board not in smart_boards collection |
| 403 | `ACCOUNT_DISABLED: ...` | Board account disabled in Firebase Console |
| 403 | `SLOT_OWNERSHIP_MISMATCH: ...` | Preflight for a slot not in this board's classroom |
| 403 | `SESSION_OWNERSHIP_MISMATCH: ...` | Terminate for a session not owned by this board |
| 404 | `Timetable slot not found` | Invalid slot_id in preflight |
| 503 | — | Redis unavailable (from ignite endpoint) |
