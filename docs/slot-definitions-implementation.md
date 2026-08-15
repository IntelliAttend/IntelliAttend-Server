# Slot Definitions & Break Representation — Implementation Plan

## Context

### Problem Statement

Currently, break timings in the IntelliAttend system are **implicit gaps** between class periods — no database rows represent them. The SmartBoard has to infer breaks from time gaps between consecutive `timetable_slots` rows, which is fragile and assumption-heavy.

**Current state:**
- `timetable_slots` table stores only class periods (lectures/labs)
- `slot_type` field supports `"regular"`, `"lab"`, and `"break"` values
- No rows with `slot_type="break"` actually exist in the database
- `SlotDefinitionService` synthesizes slot definitions from `timetable_slots` rows by deduplicating (start_time, end_time) pairs — but since no break rows exist, breaks are never included
- Board hydration sends `"slot_definitions": {}` (hardcoded empty dict)
- SmartBoard must calculate break times from time gaps between periods

**Example of implicit gaps:**
```
Period I:   9:30 - 10:20
Period II:  10:20 - 11:10
            ──────────────  ← 10-min break (implicit, not in DB)
Period III: 11:20 - 12:10
            ──────────────  ← 40-min lunch break (implicit, not in DB)
Period IV:  12:50 - 13:50
```

### Why This Matters

1. **No assumptions** — Break timings must be explicitly defined, not inferred
2. **Enterprise grade** — Production systems need explicit data, not heuristics
3. **SmartBoard rendering** — Board needs to know which slots are breaks to render them differently (greyed out, no attendance)
4. **Consistency** — All consumers (SmartBoard, Faculty, Student) should see the same time grid
5. **Customizability** — Schools may have different break types (short break, lunch, tea break, prayer break)

---

## Design Decisions

### User Choices

| Decision | Choice |
|----------|--------|
| **Storage approach** | Separate `slot_definitions` table (not rows in timetable_slots) |
| **Break types** | Custom labels (free-text: "Lunch Break", "Short Break", "Prayer Break") |
| **Hydration payload** | Include breaks in schedule list with `isBreak=true` flag |
| **Faculty hydration** | Yes, include slot_definitions in faculty hydration payload |

### Design Principles

1. **No assumptions** — Every piece of data is explicitly stored and retrieved
2. **Single source of truth** — `slot_definitions` table is the authoritative time grid
3. **Backward compatible** — Existing timetable_slots continue to work; slot_definitions enriches them
4. **Production grade** — Proper migrations, validation, error handling, caching
5. **Consistent** — Same time grid across all consumers (Board, Faculty, Student)

---

## Architecture

### Data Model

```
┌─────────────────────────────────────────────────────────────┐
│                    slot_definitions                          │
├─────────────────────────────────────────────────────────────┤
│ id              SERIAL PRIMARY KEY                          │
│ institution_id  VARCHAR FK → institutions.id                │
│ period_number   INTEGER (1, 2, 3...)                        │
│ period_name     VARCHAR(100) ("Period 1", "Lunch Break")    │
│ start_time      TIME                                        │
│ end_time        TIME                                        │
│ is_break        BOOLEAN (TRUE for breaks)                   │
│ slot_type       VARCHAR(30) ("regular", "break", "lab")     │
│ sort_order      INTEGER (display ordering)                  │
│ created_at      TIMESTAMP                                   │
│ updated_at      TIMESTAMP                                   │
├─────────────────────────────────────────────────────────────┤
│ UNIQUE(institution_id, period_number)                       │
│ UNIQUE(institution_id, start_time, end_time)                │
└─────────────────────────────────────────────────────────────┘
                              │
                              │ 1:N (optional FK)
                              ▼
┌─────────────────────────────────────────────────────────────┐
│                    timetable_slots                           │
├─────────────────────────────────────────────────────────────┤
│ id                    SERIAL PRIMARY KEY                    │
│ course_code           VARCHAR FK → courses.code             │
│ faculty_id            VARCHAR FK → users.id                 │
│ section_id            VARCHAR FK → sections.id              │
│ room_id               VARCHAR FK → rooms.id                 │
│ slot_type             VARCHAR(30) ("regular", "lab")        │
│ day_of_week           INTEGER (1-7)                         │
│ start_time            TIME                                  │
│ end_time              TIME                                  │
│ slot_definition_id    INTEGER FK → slot_definitions.id      │ ← NEW
│ created_at            TIMESTAMP                             │
│ updated_at            TIMESTAMP                             │
└─────────────────────────────────────────────────────────────┘
```

### Hydration Payload Structure

**Board Hydration:**
```json
{
  "profile": { ... },
  "schedule": {
    "monday": [
      {
        "slot_id": "123",
        "course_code": "AIML401",
        "course_name": "Deep Learning",
        "faculty_id": "faculty@mrcet.ac.in",
        "faculty_name": "Sk. Mubeen Taj",
        "section_id": "SEC-4A",
        "section_name": "CSE_AIML_4A",
        "room_number": "101",
        "day_of_week": "monday",
        "start_time": "09:30",
        "end_time": "10:20",
        "slot_type": "regular",
        "class_type": "Lecture",
        "is_break": false,
        "period_number": 1,
        "period_name": "Period 1"
      },
      {
        "slot_id": "break-1",
        "course_code": null,
        "course_name": null,
        "faculty_id": null,
        "faculty_name": null,
        "section_id": null,
        "section_name": null,
        "room_number": null,
        "day_of_week": "monday",
        "start_time": "10:20",
        "end_time": "10:30",
        "slot_type": "break",
        "class_type": "Break",
        "is_break": true,
        "period_number": 2,
        "period_name": "Short Break"
      },
      ...
    ]
  },
  "schedule_list": [ ... ],
  "rosters": { ... },
  "sections": { ... },
  "slot_definitions": {
    "slots": [
      {
        "id": 1,
        "period_number": 1,
        "period_name": "Period 1",
        "start": "09:30",
        "end": "10:20",
        "is_break": false,
        "slot_type": "regular"
      },
      {
        "id": 2,
        "period_number": 2,
        "period_name": "Short Break",
        "start": "10:20",
        "end": "10:30",
        "is_break": true,
        "slot_type": "break"
      },
      ...
    ],
    "settings": {
      "lectureDuration": 50,
      "labDuration": 180
    }
  },
  "current_server_time": "2026-08-10T12:00:00Z",
  "timezone": "Asia/Kolkata"
}
```

**Faculty Hydration:**
```json
{
  "profile": { ... },
  "faculty_profile": { ... },
  "cohorts": [ ... ],
  "schedule": { ... },
  "schedule_list": [ ... ],
  "rosters": { ... },
  "topics": { ... },
  "attendance_stats": { ... },
  "slot_definitions": { ... },    // NEW - same structure as board
  "current_server_time": "...",
  "timezone": "Asia/Kolkata"
}
```

---

## Implementation Plan

### Phase 1: Database Schema & Migration

**Files to create/modify:**
- `alembic/versions/xxxx_add_slot_definitions_table.py` — **NEW**
- `app/models/slot_definition.py` — **NEW**

**Tasks:**
1. Create Alembic migration for `slot_definitions` table
2. Create `SlotDefinition` SQLAlchemy model
3. Add `slot_definition_id` FK column to `timetable_slots` table
4. Create indexes for performance

### Phase 2: Seed Slot Definitions

**Files to create:**
- `scripts/seed_slot_definitions.py` — **NEW**

**Tasks:**
1. Read existing `timetable_slots` to extract unique (start_time, end_time) pairs
2. Sort by start_time to assign period numbers
3. Insert break slots for known gaps (10:20-10:30, 11:10-11:20, 12:10-12:50)
4. Assign custom labels ("Period 1", "Short Break", "Lunch Break", etc.)
5. Link existing `timetable_slots` rows to their matching `slot_definitions`

### Phase 3: Rewrite SlotDefinitionService

**Files to modify:**
- `app/services/academic/slot_definition_service.py` — **REWRITE**

**Tasks:**
1. Change `get_definitions()` to read from `slot_definitions` table
2. Change `save_definitions()` to upsert into `slot_definitions` table
3. Update `resolve_slot()` to lookup by period_number or id
4. Update `is_break_slot()` to check `is_break` column directly
5. Remove `_detect_time_changes()` and `_update_matching_timetable_slots()` (fragile positional-index matching)
6. Add `get_definitions_by_institution()` for multi-institution support
7. Add Redis caching with proper invalidation

### Phase 4: Update Board Hydration Service

**Files to modify:**
- `app/services/board/board_hydration_service.py` — **MODIFY**

**Tasks:**
1. Update `_get_schedule()` to merge timetable_slots with slot_definitions
2. Insert break slots between class slots based on slot_definitions
3. Add `is_break`, `period_number`, `period_name` to each slot dict
4. Populate `slot_definitions` field in hydration payload (currently empty `{}`)
5. Update `get_hydration_package()` to include slot_definitions
6. Update `_build_schedule_flat_list()` to handle break slots

### Phase 5: Update Faculty Hydration Service

**Files to modify:**
- `app/services/academic/faculty_hydration_service.py` — **MODIFY**

**Tasks:**
1. Fetch slot_definitions for the faculty's institution
2. Insert break slots in faculty schedule (same logic as board)
3. Add `slot_definitions` to faculty hydration payload
4. Add `is_break`, `period_number`, `period_name` to schedule slots

### Phase 6: Update Admin API

**Files to modify:**
- `app/api/v1/main.py` — **MODIFY**

**Tasks:**
1. Update `GET /api/v1/admin/slot-definitions` to return new fields
2. Update `PUT /api/v1/admin/slot-definitions` to validate and upsert
3. Add `POST /api/v1/admin/slot-definitions` for creating new definitions
4. Add `DELETE /api/v1/admin/slot-definitions/{id}` for removing definitions
5. Add proper validation (no overlapping times, valid time format)

### Phase 7: Update Timetable Module

**Files to modify:**
- `app/modules/timetable/schemas.py` — **MODIFY**
- `app/modules/timetable/service.py` — **MODIFY**

**Tasks:**
1. Add `slot_definition_id: int | None` to `TimetableSlotCreate/Update/Response`
2. Add `period_number: int | None` to response schemas
3. Validate that slot times match definition when `slot_definition_id` provided
4. Auto-resolve `slot_definition_id` from times if not provided

### Phase 8: Update Student Hydration (if applicable)

**Files to check/modify:**
- `app/api/v1/student.py` — **CHECK**

**Tasks:**
1. Check if student hydration exists and includes schedule data
2. If yes, add slot_definitions to student hydration payload

### Phase 9: Validation & Testing

**Tasks:**
1. Run Alembic migration
2. Run seed script
3. Test board hydration endpoint
4. Test faculty hydration endpoint
5. Test admin slot-definitions API
6. Verify break slots appear in schedule
7. Verify `is_break` flag is correct
8. Verify `period_number` and `period_name` are correct

---

## Todo List

- [x] **Phase 1:** Create Alembic migration for `slot_definitions` table
- [x] **Phase 1:** Create `SlotDefinition` SQLAlchemy model
- [x] **Phase 1:** Add `slot_definition_id` FK to `timetable_slots`
- [x] **Phase 2:** Create seed script for slot definitions
- [x] **Phase 2:** Run seed script and verify data
- [x] **Phase 3:** Rewrite `SlotDefinitionService` to use new table
- [x] **Phase 3:** Add Redis caching for slot definitions
- [x] **Phase 4:** Update board hydration to include break slots
- [x] **Phase 4:** Populate `slot_definitions` in board hydration payload
- [x] **Phase 5:** Update faculty hydration to include break slots
- [x] **Phase 5:** Add `slot_definitions` to faculty hydration payload
- [x] **Phase 6:** Update admin API endpoints
- [x] **Phase 6:** Add validation for slot definitions
- [x] **Phase 7:** Update timetable module schemas
- [x] **Phase 7:** Add validation against slot definitions
- [x] **Phase 8:** Check and update student hydration
- [x] **Phase 9:** Run migrations and verify
- [x] **Phase 9:** Test all hydration endpoints
- [x] **Phase 9:** Verify break rendering in SmartBoard

---

## Files Summary

### New Files
| File | Description |
|------|-------------|
| `app/models/slot_definition.py` | SlotDefinition SQLAlchemy model |
| `alembic/versions/xxxx_add_slot_definitions_table.py` | Migration for slot_definitions table |
| `scripts/seed_slot_definitions.py` | Seed script to populate slot definitions |

### Modified Files
| File | Changes |
|------|---------|
| `app/models/enrollment.py` | Add `slot_definition_id` FK to TimetableSlot |
| `app/services/academic/slot_definition_service.py` | Rewrite to use slot_definitions table |
| `app/services/board/board_hydration_service.py` | Include break slots in schedule |
| `app/services/academic/faculty_hydration_service.py` | Include break slots and slot_definitions |
| `app/api/v1/main.py` | Update slot-definitions endpoints |
| `app/modules/timetable/schemas.py` | Add slot_definition_id field |
| `app/modules/timetable/service.py` | Add validation against definitions |
| `app/api/v1/student.py` | Add slot_definitions to student hydration |

---

## Risk Mitigation

| Risk | Mitigation |
|------|------------|
| **Breaking existing timetable_slots** | Add `slot_definition_id` as nullable FK; existing data continues to work |
| **Performance impact** | Redis caching with 1-hour TTL; slot_definitions rarely change |
| **Data inconsistency** | Unique constraints prevent duplicate periods; validation in admin API |
| **Migration failure** | Alembic migration is reversible; seed script is idempotent |
| **SmartBoard rendering** | `is_break` flag allows board to render breaks differently without breaking existing logic |

---

## Success Criteria

1. ✅ `slot_definitions` table exists with proper schema
2. ✅ Break slots are explicitly defined in the database
3. ✅ Board hydration includes break slots with `is_break=true`
4. ✅ Faculty hydration includes `slot_definitions` payload
5. ✅ Admin API can CRUD slot definitions
6. ✅ No assumptions — all timings are explicit
7. ✅ Custom labels supported ("Lunch Break", "Short Break", etc.)
8. ✅ Existing timetable functionality unaffected

---

## Implementation Summary

### Files Created

| File | Description |
|------|-------------|
| `backend/app/models/slot_definition.py` | SlotDefinition SQLAlchemy model with proper constraints |
| `backend/alembic/versions/0026_add_slot_definitions_table.py` | Migration for slot_definitions table + FK on timetable_slots |
| `backend/scripts/seed_slot_definitions.py` | Seed script to populate slot definitions from existing timetable_slots |

### Files Modified

| File | Changes |
|------|---------|
| `backend/app/models/enrollment.py` | Added `slot_definition_id` FK to TimetableSlot model |
| `backend/app/models/institution.py` | Added `slot_definitions` relationship |
| `backend/app/services/academic/slot_definition_service.py` | Rewritten to read from slot_definitions table instead of synthesizing from timetable_slots |
| `backend/app/services/board/board_hydration_service.py` | Updated to include break slots in schedule and populate slot_definitions payload |
| `backend/app/services/academic/faculty_hydration_service.py` | Updated to include break slots in schedule and populate slot_definitions payload |
| `backend/main.py` | Updated admin API endpoints with proper institution_id resolution and validation |
| `backend/app/modules/timetable/schemas.py` | Added `slot_definition_id`, `period_number`, `period_name`, `is_break` fields |
| `backend/app/api/v1/student.py` | Updated student hydration to include slot_definitions payload |

### Key Features Implemented

1. **Explicit Break Representation**: Break slots are now stored as rows in the `slot_definitions` table with `is_break=true` flag. No more implicit gaps.

2. **Custom Labels**: Each slot definition has a `period_name` field that can be any custom label (e.g., "Lunch Break", "Short Break", "Tea Break", "Prayer Break").

3. **Institution-Scoped**: All slot definitions are scoped to an institution via `institution_id` FK.

4. **Period Numbering**: Each slot has a `period_number` (1, 2, 3...) and `sort_order` for display ordering.

5. **Break Insertion in Hydration**: Both board and faculty hydration services now insert break slots between class slots based on slot_definitions.

6. **Slot Definition ID Linking**: Each timetable_slot can now be linked to a slot_definition via `slot_definition_id` FK.

7. **Admin API**: Full CRUD endpoints for managing slot definitions with proper validation.

8. **Redis Caching**: Slot definitions are cached in Redis with 1-hour TTL for performance.

### Database Schema

```sql
CREATE TABLE slot_definitions (
    id              SERIAL PRIMARY KEY,
    institution_id  VARCHAR(20) REFERENCES institutions(id) ON DELETE CASCADE,
    period_number   INTEGER NOT NULL,
    period_name     VARCHAR(100) NOT NULL,
    start_time      TIME NOT NULL,
    end_time        TIME NOT NULL,
    is_break        BOOLEAN NOT NULL DEFAULT FALSE,
    slot_type       VARCHAR(30) NOT NULL DEFAULT 'regular',
    sort_order      INTEGER NOT NULL,
    created_at      TIMESTAMP NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMP NOT NULL DEFAULT NOW(),
    UNIQUE(institution_id, period_number),
    UNIQUE(institution_id, start_time, end_time),
    CHECK(slot_type IN ('regular', 'break', 'lab')),
    CHECK(start_time < end_time)
);

-- Added to timetable_slots
ALTER TABLE timetable_slots ADD COLUMN slot_definition_id INTEGER REFERENCES slot_definitions(id) ON DELETE SET NULL;
CREATE INDEX ix_timetable_slots_slot_definition ON timetable_slots(slot_definition_id);
```

### Hydration Payload Structure

**Board Hydration:**
```json
{
  "profile": { ... },
  "schedule": {
    "monday": [
      {
        "slot_id": "123",
        "course_code": "AIML401",
        "start_time": "09:30",
        "end_time": "10:20",
        "is_break": false,
        "period_number": 1,
        "period_name": "Period 1"
      },
      {
        "slot_id": "break-1",
        "start_time": "10:20",
        "end_time": "10:30",
        "is_break": true,
        "period_number": 2,
        "period_name": "Short Break"
      },
      ...
    ]
  },
  "slot_definitions": {
    "slots": [
      {
        "id": 1,
        "period_number": 1,
        "period_name": "Period 1",
        "start": "09:30",
        "end": "10:20",
        "is_break": false,
        "slot_type": "regular"
      },
      ...
    ],
    "settings": {
      "lectureDuration": 50,
      "labDuration": 180
    }
  },
  ...
}
```

### Deployment Steps

1. **Run Migration:**
   ```bash
   cd backend
   alembic upgrade head
   ```

2. **Run Seed Script:**
   ```bash
   python scripts/seed_slot_definitions.py
   ```

3. **Verify Data:**
   ```sql
   SELECT * FROM slot_definitions WHERE institution_id = 'mrcet_001' ORDER BY sort_order;
   SELECT COUNT(*) FROM timetable_slots WHERE slot_definition_id IS NOT NULL;
   ```

4. **Test Hydration Endpoints:**
   - Board: `GET /api/v1/board/hydrate`
   - Faculty: `GET /api/v1/faculty/hydrate`
   - Student: `GET /api/v1/student/hydrate`
   - Admin: `GET /api/v1/admin/slot-definitions`
