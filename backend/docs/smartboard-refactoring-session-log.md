# SmartBoard System Refactoring — Session Log

> **Date**: 2026-05-05  
> **Engineer**: Team  
> **Scope**: SmartBoard registration, Redis caching, collection consolidation, OTP flow redesign, SmartBoard ID-Only alignment

---

## 1. Problem Statement

### Original Issues

1. **Slow context resolution**: SmartBoard sync required 2-3 Firestore reads per request (smartboard → classroom → timetable)
2. **Dual collections**: Both `smart_boards` and `smartboards` existed causing data inconsistency
3. **Admin UX confusion**: Admin had to know both `classroom_id` and `smartboard_id` separately
4. **OTP registration failures**: 404 errors due to field name mismatches (`room_id` vs `classroom_id`)
5. **Room mismatch errors**: Board registered to one room but sessions started in another

---

## 2. SmartBoard ↔ Classroom Database Relationship

### Final Design

```
SmartBoard (IASB-4208) → classroom_id: room_4208 → timetable_slots (by smartboard_id)
       │                                              │
       │  fingerprint: c1b0c7c9...                    │
       │  status: ACTIVE                               │
       ▼                                              ▼
  smart_boards/{fingerprint} ──→  sessions (inherited classroom)
```

| Entity | Key Field | Linked To |
|--------|-----------|-----------|
| **SmartBoard** | `smartboard_id`, `fingerprint` | `classroom_id` |
| **Classroom** | `classroom_id` (document ID) | `smartboard_id` |
| **Timetable Slot** | `slot_id` | `smartboard_id`, `classroom_id`, `section_id`, `faculty_emails` |
| **Session** | `session_id` | `slot_id`, `classroom_id`, `section_id` |
| **ActiveSession** | `session_id` (same doc) | Live QR token + attendance counter |

---

## 3. Redis-Cached Fast Path

### Design Doc: `docs/smartboard-fast-path-design.md`

**Three-layer strategy**:

| Layer | Key | Value | TTL |
|-------|-----|-------|-----|
| Redis Fast Cache | `sb:map:{fingerprint}` | `{smartboard_id, classroom_id, status}` | 24h |
| Firestore Auth | `smart_boards/{fingerprint}` | Full registration data | Permanent |
| Timetable Index | `timetable_slots.smartboard_id` | Slot data | Permanent |

**Flow**:
```
Request → Redis sb:map:{fingerprint} → HIT → timetable by smartboard_id
                                    → MISS → smart_boards → cache → timetable
```

**Expected performance**: ~50ms warm, ~200ms cold (vs ~800ms before)

### New Endpoint: `GET /api/v1/board/sync-context-fast`

Accepts `X-Device-ID` header (fingerprint), returns enriched weekly schedule with Redis-cached board resolution.

### Cache Invalidation

- On re-registration: `SmartBoardContextService.invalidate_cache(fingerprint)`
- 24-hour TTL auto-eviction

---

## 4. Collection Consolidation

### Before
```
smart_boards/  ← Used by: session_service, security.py, board_auth_service, verify_board_signature
smartboards/   ← Created by: recent changes, duplicate
```

### After
```
smart_boards/  ← ONLY collection (canonical)
smartboards/   ← DELETED
```

### Migration Steps
1. Migrated all `smartboards` → `smart_boards` (skipped duplicates)
2. Deleted all `smartboards` collection documents
3. Updated all code references: `db.collection("smartboards")` → `SmartBoardService.COLLECTION_NAME`
4. Cleared Redis cache

### Files Changed
| File | Change |
|------|--------|
| `app/api/v1/board.py` | All `smartboards` → `SmartBoardService.COLLECTION_NAME` |
| `app/services/smartboard_context_service.py` | Same |
| `app/services/board_auth_service.py` | Cache invalidation added |

---

## 5. OTP Registration Flow Redesign

### Before
Admin had to enter **Classroom ID** separately:
```
POST /board/register/request-otp
  { classroom_id: "room_4208" }
```

### After
Admin only enters **SmartBoard ID** — server resolves classroom internally:
```
POST /board/register/request-otp
  { classroom_id: "IASB-4208" }  ← App sends SmartBoard ID in classroom_id field

Server resolves: IASB-4208 → room_4208 → issues OTP
```

### Complete Registration Flow

```
┌───────────────┐     ┌──────────┐     ┌─────────────┐
│  SmartBoard   │────▶│  Server  │────▶│ Admin Email │
│  App          │     │          │     │             │
└───────┬───────┘     └────┬─────┘     └──────┬──────┘
        │                  │                  │
        │ 1. POST /board/  │                  │
        │    register/     │ 2. Sends OTP     │
        │    request-otp   │────────────────▶│
        │  {IASB-4208}    │                  │
        │                  │ 3. Admin reads  │
        │ 4. POST /board/  │    OTP          │
        │    register      │                  │
        │  {IASB-4208,    │ 5. Validates     │
        │   otp,          │    OTP + creates │
        │   fingerprint}  │    records        │
        │                  │                  │
        │ 6. Returns:      │                  │
        │    board_id,     │                  │
        │    access_token, │                  │
        │    refresh_token │                  │
        │◀─────────────────│                  │
```

### Registration Data Stored

```json
// smart_boards/{fingerprint} — primary auth record
{
  "board_id": "IASB-4208",
  "fingerprint": "c1b0c7c92298024b...",
  "classroom_id": "room_4208",
  "device_name": "SmartBoard IASB-4208",
  "status": "ACTIVE",
  "metadata": { ... }
}

// smart_boards/{board_id} — alias for fast lookup
{ same data, keyed by "IASB-4208" }
```

---

## 6. Bug Fixes

### Bug 1: Field Name Mismatch (`smartboard_service.py:112`)
**Problem**: `verify_device_binding()` checked `data.get("room_id")` but record stores `classroom_id` → always `None` → false room mismatch.

**Fix**:
```python
# Before
if data.get("room_id") != room_id:

# After
registered_room = data.get("room_id") or data.get("classroom_id")
if registered_room != room_id:
```

### Bug 2: Registration Stored Under Wrong Key
**Problem**: Registration created `smart_boards/IASB-4208` but not `smart_boards/{fingerprint}`. Device verification looks up by fingerprint → record not found.

**Fix**: Registration now writes to BOTH `fingerprint` (primary auth key) and `board_id` (fast lookup alias).

### Bug 3: Gunicorn Not Reloading
**Problem**: Code changes weren't picked up because Gunicorn doesn't auto-reload.

**Fix**: Kill and restart Gunicorn process on every code change during development.

### Bug 4: Classroom Renaming Confusion
**Problem**: Multiple renames between `room_4208` ↔ `IASB-4208` caused data drift across `classrooms`, `smart_boards`, `timetable_slots`.

**Fix**: Final canonical mapping:
- `classrooms/room_4208` — classroom document
- `smart_boards/IASB-4208` — alias document
- `smart_boards/c1b0c7c9...` — fingerprint document (primary auth)
- `classrooms.room_4208.smartboard_id` → `IASB-4208`

---

## 7. Current SmartBoard Inventory

| SmartBoard ID | Fingerprint | Classroom | Status |
|---------------|-------------|-----------|--------|
| **IASB-4208** | `c1b0c7c922...` | `room_4208` | **ACTIVE** |
| CSE-LH-01 | `CSE-LH-01` | `None` | `active` |
| test-fingerprint-123 | test data | `None` | `ACTIVE` |

### Classroom → SmartBoard Assignments

| Classroom | SmartBoard |
|-----------|-----------|
| `room_4103` | CSE-4103 |
| **`room_4208`** | **IASB-4208** |
| `room_4209` | CSE-4209 |
| `room_4210` | CSE-4210 |
| `room_4211` | CSE-4211 |
| `room_4212` | CSE-4212 |

---

## 8. Files Created/Modified

### New Files
| File | Purpose |
|------|---------|
| `app/services/smartboard_context_service.py` | Redis-cached board resolution + fast timetable queries |
| `docs/smartboard-fast-path-design.md` | Architecture design document |

### Modified Files
| File | Changes |
|------|---------|
| `app/api/v1/board.py` | SmartBoard ID resolution, cache invalidation, new `/sync-context-fast` endpoint |
| `app/services/board_auth_service.py` | Dual-key registration (fingerprint + board_id), cache invalidation |
| `app/services/smartboard_service.py` | Field name fix (`room_id` → `classroom_id` fallback) |
| `docs/smartboard-fast-path-design.md` | Updated collection name |

---

## 9. Cleanup — Removed Unused Code

After confirming the Firebase-first architecture, the following code was removed:

| File | Action | Reason |
|------|--------|--------|
| `app/services/smartboard_context_service.py` | **Deleted** | Redis cache layer for REST fast path. Board now uses Firebase listeners directly — no server-side caching needed. |
| `GET /board/sync-context-fast` endpoint | **Removed** from `board.py` | Used the deleted service. Board gets schedule via Firebase, not REST. |
| Cache invalidation in `board_auth_service.py` | **Removed** | Called `SmartBoardContextService.invalidate_cache()`. No cache to invalidate. |
| Redundant fallback in `_verify_board_signature()` | **Removed** | Did the same Firestore lookup twice (bug). Single lookup sufficient since both fingerprint and board_id are document IDs. |

---

## 10. SmartBoard ID Alignment — Phase 2

After receiving updated requirements from the SmartBoard team, the system was aligned to the **SmartBoard ID-Only** model:

### Changes Made

| Change | File | Details |
|--------|------|---------|
| Backfill `smart_board_id` on timetable_slots | Firestore (direct) | 28 slots for `IASB-4208`, all days Mon–Sat |
| Add room metadata to `smart_boards/IASB-4208` | Firestore (direct) | `room_name`, `building`, `department`, `capacity` |
| Add `smart_board_id` param to `create_active_session` | `app/services/active_sessions_service.py:31` | New field in ActiveSessions documents |
| Pass `smart_board_id` from classroom lookup | `app/services/session_service.py:599` | Resolves via `classrooms/{room_id}.smartboard_id` |
| Inject metadata at registration | `app/services/board_auth_service.py:56` | Pulls room metadata and writes to `smart_boards/{board_id}` |
| Deploy composite indexes | `firestore.indexes.json` | `timetable_slots(smart_board_id, day_of_week)`, `ActiveSessions(smart_board_id, status)` |
| Updated architecture docs | `docs/smartboard-architecture-final.md` | New Firestore queries, metadata fields, indexes |
| Updated integration manifest | `integration_requirements.md` | Finalized with implementation status |

### Verification Results

| Query | Result |
|-------|--------|
| `timetable_slots.where('smart_board_id', '==', 'IASB-4208').where('day_of_week', '==', 'Friday')` | ✅ 4 slots |
| `timetable_slots.where('smart_board_id', '==', 'IASB-4208').where('day_of_week', '==', 'Saturday')` | ✅ 5 slots |
| `ActiveSessions.where('smart_board_id', '==', 'IASB-4208').where('status', '==', 'active')` | ✅ 0 (no active sessions at test time) |
| `smart_boards/IASB-4208` metadata | ✅ Hall 4208, Block 4, CS, 70 |

---

## 11. Open Questions / TODO

- [ ] Clean up stale `board_auth_tokens` (6 revoked tokens remain)
- [ ] Standardize case for status field (`ACTIVE` vs `active`)
- [ ] Backfill `smart_board_id` on ALL timetable slots (not just room_4208) for other classrooms
