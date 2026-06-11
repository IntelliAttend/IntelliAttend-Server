# SmartBoard Fast Path — DEPRECATED

> **Status**: Deprecated (2026-05-05)  
> **Replaced by**: `docs/smartboard-architecture-final.md`

---

## Why This Was Deprecated

The original design proposed a Redis-cached REST fast path for SmartBoard context resolution. However, the architecture was changed to a **Firebase-first model** where:

1. The server handles **only** OTP registration (one-time)
2. The board uses **Firestore real-time listeners** directly for all ongoing data (schedule, sessions, attendance)
3. No REST endpoints are needed after registration

This eliminates the need for:
- Redis cache layer (`smartboard_context_service.py` — **deleted**)
- `/sync-context-fast` REST endpoint — **removed**
- Server-side timetable queries — **unnecessary**

## What Remains

The registration flow (OTP request + verify) still uses the same SmartBoard → classroom resolution logic in `board.py`. The board sends its SmartBoard ID, and the server maps it to the correct `classroom_id`. After registration, the board connects directly to Firebase.

## Files Removed

| File | Status | Reason |
|------|--------|--------|
| `app/services/smartboard_context_service.py` | Deleted | Redis caching service — unused with Firebase-first |
| `GET /board/sync-context-fast` | Removed | Dependent on deleted service |

## See Also

- `docs/smartboard-architecture-final.md` — Current architecture
- `docs/smartboard-refactoring-session-log.md` — Session log of changes
