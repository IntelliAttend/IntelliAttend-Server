# SmartBoard Architecture — Firebase-First Design

> **Date**: 2026-05-05  
> **Status**: Production  
> **Collection**: `smart_boards` (canonical, single source)

---

## Architecture Overview

The SmartBoard system uses a **two-phase model**:

### Phase 1: Server Registration (One-Time)
The board calls the backend server **only** for OTP-based registration. After that, the server is no longer involved in the board's operation.

### Phase 2: Firebase Real-Time Sync (Ongoing)
The board sets up **WebSocket real-time connections** directly. No more polling — real-time updates via WebSocket for schedule, sessions, or attendance data.

```
┌──────────────────┐     ┌──────────┐     ┌──────────────────┐
│  SmartBoard App  │────▶│  Server  │────▶│  Firebase Auth   │
│                  │     │  (OTP)   │     │  Tokens + Data   │
└──────────────────┘     └──────────┘     └────────┬─────────┘
                                                   │
                    After registration, the board  │
                    connects directly to Firebase ─┘
                    via real-time listeners.
```

---

## Database Schema

### `smart_boards` Collection (Canonical)

Documents exist under **two keys** for the same board:

```
smart_boards/
  ├── IASB-4208                     ← Alias (human-readable, board queries this)
  │     ├── board_id: "IASB-4208"
  │     ├── fingerprint: "c1b0c7c9..."
  │     ├── classroom_id: "room_4208"
  │     ├── device_name: "SmartBoard IASB-4208"
  │     ├── status: "ACTIVE"
  │     ├── metadata: { ... }
  │     ├── room_name: "Hall 4208"        ← Display name for board UI
  │     ├── building: "Block 4"           ← Building name
  │     ├── department: "Computer Science" ← Department
  │     ├── capacity: 70                  ← Room capacity
  │     └── registered_at: timestamp
  │
  └── c1b0c7c92298024b...         ← Primary (fingerprint, used for auth)
        └── (same data as above)
```

| Field | Type | Purpose |
|-------|------|---------|
| `board_id` | string | Human-readable name (e.g., `IASB-4208`) |
| `fingerprint` | string | Device hardware signature (SHA-256) |
| `classroom_id` | string | Firestore classroom document ID |
| `device_name` | string | Display name |
| `status` | string | `ACTIVE`, `PENDING_REGISTRATION`, `MAINTENANCE` |
| `metadata` | map | Hardware details (MAC, IP, hostname, manufacturer) |
| `registered_at` | timestamp | Registration time |
| `last_seen_at` | timestamp | Heartbeat |

### `classrooms` Collection

```
classrooms/
  └── room_4208
        ├── smartboard_id: "IASB-4208"   ← Links room to board
        ├── room_number: "4208"
        ├── building: "Block 4"
        └── ...
```

### `timetable_slots` Collection

The board listens to this collection filtered by `smart_board_id` + `day_of_week`:

```dart
FirebaseFirestore.instance
    .collection('timetable_slots')
    .where('smart_board_id', isEqualTo: 'IASB-4208')
    .where('day_of_week', isEqualTo: 'Monday')
    .snapshots()
    .listen((snapshot) => updateLocalSchedule(snapshot.docs));
```

| Field | Type | Purpose |
|-------|------|---------|
| `smart_board_id` | string | **Primary filter** — the board's ID (e.g., `IASB-4208`) |
| `classroom_id` | string | Legacy room reference (e.g., `room_4208`) |
| `section_id` | string | Student group |
| `subject_id` | string | Subject |
| `faculty_emails` | array | Assigned faculty |
| `day_of_week` | string | Monday–Saturday (capitalized) |
| `start_time` | string | HH:MM |
| `end_time` | string | HH:MM |

### `ActiveSessions` Collection

The board listens to this for live QR tokens and attendance status:

```dart
FirebaseFirestore.instance
    .collection('ActiveSessions')
    .where('smart_board_id', isEqualTo: 'IASB-4208')
    .where('status', isEqualTo: 'active')
    .snapshots()
    .listen((snapshot) => updateLiveSessions(snapshot.docs));
```

---

## Registration Flow

### Step 1: Request OTP
```
POST /api/v1/board/register/request-otp
Body: { "classroom_id": "IASB-4208" }   ← App sends SmartBoard ID

Server resolves: IASB-4208 → room_4208 → generates OTP
Response: { "status": "success", "smartboard_id": "IASB-4208", "classroom_id": "room_4208" }
```

### Step 2: Verify OTP
```
POST /api/v1/board/register
Body: {
  "classroom_id": "IASB-4208",
  "hardware_fingerprint": "c1b0c7c9...",
  "otp": "123456",
  "device_name": "SmartBoard IASB-4208",
  "metadata": { ... }
}

Server:
  1. Validates OTP
  2. Creates smart_boards/{fingerprint} (primary record)
  3. Creates smart_boards/{board_id} (alias)
  4. Updates classrooms/{classroom_id}.smartboard_id
  5. Generates JWT access_token + refresh_token
  6. Logs audit event

Response: {
  "board_id": "IASB-4208",
  "classroom_id": "room_4208",
  "access_token": "...",
  "refresh_token": "...",
  "message": "Device registered successfully"
}
```

### After Registration — Board Sets Up Firebase Listeners

The board now has `classroom_id: "room_4208"` and sets up listeners:

| Listener | Firestore Query | Data Received |
|----------|----------------|---------------|
| **Schedule** | `timetable_slots.where('smart_board_id', '==', 'IASB-4208').where('day_of_week', '==', 'Monday')` | Today's timetable |
| **Live Sessions** | `ActiveSessions.where('smart_board_id', '==', 'IASB-4208').where('status', '==', 'active')` | Active QR tokens |
| **Attendance** | `ActiveSessions/{sessionId}/Attendance` | Real-time attendance |
| **Overrides** | `timetable_overrides.where('date', '==', '2026-05-05')` | Schedule changes |

**No more server calls needed.**

---

## Server Endpoints Summary

| Endpoint | Purpose | Used By |
|----------|---------|---------|
| `POST /board/register/request-otp` | Request registration OTP | Board app (one-time) |
| `POST /board/register` | Complete registration | Board app (one-time) |
| `POST /board/refresh` | Refresh JWT token | Board app (periodic) |
| ~~`GET /board/sync-context`~~ | ~~Legacy schedule sync (REST)~~ | ~~Admin dashboard only~~ |
| `GET /board/time` | High-precision server time | Board app (clock sync) |
| `POST /board/session/initiate` | Faculty OTP verification (legacy) | Board app (legacy flow) |
| `GET /board/session/resume/{room}` | Resume active session | Board app (legacy flow) |
| `POST /board/sync/vault` | Offline attendance sync | Board app |
| `POST /board/session/terminate` | End session | Board app |

---

## Security Model

| Layer | Mechanism | Purpose |
|-------|-----------|---------|
| **Registration** | OTP sent to IT admin email | Proves authorized hardware |
| **Device Auth** | Fingerprint (SHA-256 of MAC + hardware UUID) | Binds device to room |
| **JWT Tokens** | Access token (short-lived) + Refresh token (1 year) | Cryptographic auth for requests |
| **Firestore Rules** | Row-level security | Limits data access per board |
| **Room Binding** | Board can only access sessions in its registered room | Prevents cross-room access |

---

## Removed Code (and Why)

| File | Removed | Reason |
|------|---------|--------|
| `app/services/smartboard_context_service.py` | **Deleted entirely** | Redis caching was for a REST-based fast path. Board now uses Firebase listeners directly — no server-side caching needed. |
| `GET /board/sync-context-fast` endpoint | **Removed from board.py** | Used the deleted `SmartBoardContextService`. Board gets schedule via Firebase, not REST. |
| Cache invalidation in `board_auth_service.py` | **Removed** | Called the deleted `SmartBoardContextService`. No cache to invalidate. |
| Redundant fallback in `_verify_board_signature()` | **Removed** | Did the same Firestore lookup twice (bug). Single lookup is sufficient since both fingerprint and board_id are stored as document IDs. |

---

## Migration Notes

### From Legacy `smartboards` Collection
- Migrated all data to `smart_boards`
- Deleted `smartboards` collection (0 documents remaining)
- All code now uses `SmartBoardService.COLLECTION_NAME` = `"smart_boards"`

### SmartBoard ID Field Migration
- `timetable_slots.smart_board_id`: Backfilled on 28 slots for `IASB-4208` (all days Mon–Sat)
- `ActiveSessions.smart_board_id`: Now written by Faculty App on session creation via `classrooms/{room_id}.smartboard_id` lookup
- `smart_boards/{board_id}`: Now populated with `room_name`, `building`, `department`, `capacity` at registration time

---

## SmartBoard Inventory

| Board ID | Fingerprint | Classroom | Status | Metadata |
|----------|-------------|-----------|--------|----------|
| **IASB-4208** | `c1b0c7c9...` | `room_4208` | **ACTIVE** | Hall 4208, Block 4, CS, 70 seats |
| CSE-LH-01 | `CSE-LH-01` | `None` | `active` | (no metadata) |
| test-fingerprint-123 | test | `None` | `ACTIVE` | (no metadata) |

### Firestore Indexes (Deployed)

| Collection | Composite Index | Purpose |
|------------|----------------|---------|
| `timetable_slots` | `smart_board_id` + `day_of_week` | Board's daily schedule query |
| `ActiveSessions` | `smart_board_id` + `status` | Board's live session listener |

### Classroom Assignments

| Classroom | SmartBoard |
|-----------|-----------|
| `room_4103` | CSE-4103 |
| **`room_4208`** | **IASB-4208** |
| `room_4209` | CSE-4209 |
| `room_4210` | CSE-4210 |
| `room_4211` | CSE-4211 |
| `room_4212` | CSE-4212 |
