# Timetable Schema Normalization

## Problem

The legacy `timetable_slots` collection duplicated time data across every
section-day combination. Changing lunch from 12:00→12:30 required updating
~300 documents. Each document carried its own `start_time`/`end_time` strings
with no centralized time grid.

## Solution: Two-Collection Normalization

### Collection 1: `slot_definitions/{institution_id}`

The universal time grid for an institution. A single document defines ALL
time slots:

```json
{
  "slots": [
    {"id": "P1", "label": "Period 1",  "start": "09:00", "end": "09:50", "isBreak": false, "isLab": false},
    {"id": "P2", "label": "Period 2",  "start": "09:55", "end": "10:45", "isBreak": false, "isLab": false},
    {"id": "B1", "label": "Tea Break",  "start": "10:45", "end": "11:00", "isBreak": true,  "isLab": false},
    {"id": "P3", "label": "Period 3",  "start": "11:00", "end": "11:50", "isBreak": false, "isLab": false},
    {"id": "B2", "label": "Lunch",      "start": "12:45", "end": "13:45", "isBreak": true,  "isLab": false},
    {"id": "P5", "label": "Period 5",  "start": "13:45", "end": "14:35", "isBreak": false, "isLab": false},
    {"id": "L1", "label": "Lab Block",  "start": "14:00", "end": "16:00", "isBreak": false, "isLab": true}
  ],
  "updated_at": Timestamp
}
```

Changing a time requires updating ONE document. All sections pick up the
change immediately.

### Collection 2: `timetable_assignments/{doc_id}`

Maps a section+day combination to a slot definition ID and subject/faculty
data. **No `start_time`/`end_time` fields** — these are resolved at read time
from `slot_definitions`.

```json
{
  "section_id": "CSE_A_2026",
  "day_of_week": "Monday",
  "slot_id": "P1",
  "subject_id": "CS201",
  "subject_name": "Data Structures",
  "classroom_id": "LT-101",
  "faculty_emails": ["prof@cs.com"],
  "faculty_id": "prof@cs.com",
  "faculty_name": "Prof. Smith",
  "class_type": "Lecture",
  "is_lab": false,
  "created_at": Timestamp
}
```

The document ID is preserved from the legacy `timetable_slots` doc ID
(e.g. `MON_0900_cse_a`) to maintain backward compatibility with:
- Deterministic session ID derivation (`SHA256(slot_id + date)[:20]`)
- Override document references
- Existing session records

## Service Layer

### `SlotDefinitionService` (`app/services/slot_definition_service.py`)

Core time resolution service:
- `get_definitions(institution_id)` — cached fetch from Redis (1hr TTL) or PostgreSQL
- `resolve_slot(slot_id, definitions)` — find a slot definition by ID
- `get_start_minutes(slot_id, definitions)` / `get_end_minutes(...)` — resolve to minutes
- `is_break_slot(slot_id, definitions)` — detect break slots
- `enrich_assignment(assignment, definitions)` — add `start_time`/`end_time` to an assignment
- `enrich_assignments_batch(assignments, institution_id)` — batch enrichment
- `invalidate_cache(institution_id)` — force refresh after admin updates
- `_to_minutes(time_str)` — convert "HH:MM" to minutes since midnight

### `TimetableAssignmentService` (`app/services/timetable_assignment_service.py`)

Query layer for the new collection:
- `get_by_id(assignment_id)` — single assignment lookup
- `get_by_section_and_day(section_id, day_of_week)` — student timetable
- `get_by_faculty_and_day(faculty_id, day_of_week)` — faculty schedule
- `get_by_classroom_and_day(classroom_id, day_of_week)` — board timetable
- `get_by_time_range(day_of_week, time_start, time_end)` — WarmingService/SessionSweeper
- `get_all_by_faculty(faculty_id)` — full week schedule
- `get_all_by_classroom(classroom_id)` — board preflight context

All query methods automatically enrich results with resolved `start_time`/`end_time`.

## Backward Compatibility

All updated services fall back to the legacy `timetable_slots` collection
when `timetable_assignments` is empty (pre-migration state). Once the migration
script is run, services transparently switch to the new schema.

### Files Updated

| File | Change |
|------|--------|
| `app/services/slot_definition_service.py` | **New** — time resolution + Redis caching |
| `app/services/timetable_assignment_service.py` | **New** — query layer |
| `app/services/warming_service.py` | Updated queries → new schema, skip break slots |
| `app/services/schedule_service.py` | Faculty schedule, validation → new schema |
| `app/services/student_service.py` | Student timetable → new schema |
| `app/services/faculty_service.py` | Cohort extraction → new schema |
| `app/services/academic_assignment_service.py` | Override IDs include `section_id` |
| `app/services/admin_service.py` | Slot creation writes to new collection |
| `app/api/v1/board.py` | Board timetable + preflight → new schema |
| `app/api/v1/student.py` | Student timetable endpoint → new schema |
| `app/api/v1/faculty.py` | Cohorts endpoint → new schema |

### Key Design Decisions

1. **Assignment doc ID preserved** — The old `timetable_slots` document ID is
   kept as the `timetable_assignments` document ID. This ensures all session
   IDs, override references, and existing data remain consistent.

2. **Slot definition IDs are human-readable** — "P1", "P2", "B1", "L1" etc.
   Admins can easily map these to the physical timetable.

3. **Break slots are excluded from session creation** — WarmingService skips
   assignments with `_is_break: true`. The app also hides scan buttons for
   break slots.

4. **Seasonal timetables** — Maintain two `slot_definitions` documents
   (e.g. `{institution}_winter`, `{institution}_summer`). Swap by changing
   which definition the resolution service reads.

5. **Migration is additive** — The migration script creates the new collections
   without modifying old data. Rollback requires only reverting the code.

## Migration

Run the migration script after deployment:

```bash
python -m scripts.migrate_timetable_slots --institution default
```

This will:
1. Scan all existing `timetable_slots` docs
2. Build unique time blocks → create `slot_definitions/{institution}`
3. Create `timetable_assignments` for each doc (preserving IDs)
4. Leave old `timetable_slots` intact for rollback

Verify with:
```bash
python -m scripts.migrate_timetable_slots --institution default --dry-run
```
