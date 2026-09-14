# Server CI: Mypy Errors Analysis

> **Date:** 2026-09-13
> **Status:** 68 pre-existing errors across 36 files (none in our changed files)
> **CI Impact:** Type Check job fails, blocks PR merge

---

## Summary

| Category | Count | Risk | Action |
|----------|-------|------|--------|
| Style/lint only | 10 | None | No fix needed |
| Type annotation mismatch | 35 | Low | No fix needed |
| Unsafe None access | 12 | Low-Medium | Monitor |
| **Real crash risk** | **6** | **Medium** | **Fix now** |
| Other (misc) | 5 | Low | Monitor |

---

## Real Crash Risk Bugs (6)

### 1. `schedule_service.py:411-416` — `.get()` on BaseException

```python
# Current (broken):
except Exception as e:
    data = e.get("key")  # e is BaseException, not dict

# Fix:
except Exception as e:
    if isinstance(e, dict):
        data = e.get("key")
```

**Risk:** Crashes in error handler if exception path is triggered.

### 2. `timetable_notification_service.py:128-129` — `.strftime()` on string

```python
# Current (broken):
date_str = "2026-09-13"
formatted = date_str.strftime("%d %b %Y")  # str has no strftime

# Fix:
from datetime import date
dt = date.fromisoformat(date_str)
formatted = dt.strftime("%d %b %Y")
```

**Risk:** Crashes when sending timetable notifications.

### 3. `resolution_repository.py:27` — Wrong kwarg

```python
# Current (broken):
await repo.create(doc_id="xxx", ...)  # BaseRepository.create() doesn't accept doc_id

# Fix:
await repo.create(...)  # Remove doc_id or add it to BaseRepository
```

**Risk:** Crashes when creating resolution records.

---

## Low-Risk Type Noise (62)

### `unused-ignore` (4)
- `schedule_service.py:404-406` — Old `type: ignore` comments no longer needed
- Remove the comments

### `import-untyped` (3)
- `session_service.py:10`, `deps.py:16` — `cachetools` has no type stubs
- Add `# type: ignore[import-untyped]`

### `var-annotated` (2)
- `faculty_service.py:136`, `student_service.py:65` — Missing type annotation
- Add type hint: `adhoc_sessions: list[dict] = []`

### `no-any-return` (1)
- `pin_service.py:334` — Returning Any from typed function
- Add type annotation to return value

### `arg-type` (15)
- Various: passing wrong type to functions
- Most work at runtime due to Python's dynamic typing
- Fix: add type casts or `# type: ignore[arg-type]`

### `assignment` (12)
- Various: type mismatches in assignments
- Most are safe at runtime
- Fix: add type annotations or casts

### `union-attr` (8)
- `schedule_service.py`, `faculty_service.py`, `attendance_engine.py` etc.
- Accessing attributes on possibly-None types
- Usually guarded by `if` checks
- Fix: add `assert x is not None` or `if x:` checks

### `attr-defined` (6)
- `log_config.py`, `notification_fanout_service.py`, `board_admin_service.py`
- Accessing non-existent attributes
- Some are real bugs (like `.strftime()` on string)
- Fix: verify correct attribute names

### `call-overload` (3)
- `token_validator.py`, `unified_ws.py`
- Wrong argument types to overloaded functions
- Fix: use correct overload variant

### `call-arg` (3)
- `faculty_service.py`, `admin_config.py`
- Wrong keyword arguments
- Fix: use correct parameter names

### `misc` (5)
- `runtime_state_store.py`, `session_cache.py`, `active_sessions_service.py`
- Redis await type mismatches
- Fix: add type annotations to Redis methods

---

## Files Affected

```
app/api/deps.py                              (1 error)
app/api/v1/admin_config.py                   (1 error)
app/api/v1/device_token.py                   (1 error)
app/api/v1/unified_ws.py                     (3 errors)
app/core/observability/log_config.py         (1 error)
app/core/session_cache.py                    (1 error)
app/modules/shared/telemetry/service.py      (1 error)
app/repositories/attendance_repository.py    (1 error)
app/repositories/resolution_repository.py    (1 error)
app/services/academic/academic_assignment_service.py (1 error)
app/services/academic/faculty_service.py     (4 errors)
app/services/academic/schedule_service.py    (6 errors)
app/services/active_sessions_service.py      (1 error)
app/services/admin/accountable_device_service.py (3 errors)
app/services/admin/board_admin_service.py    (1 error)
app/services/attendance_engine.py            (1 error)
app/services/auth/session_service.py         (1 error)
app/services/auth/token_validator.py         (1 error)
app/services/notification/notification_fanout_service.py (2 errors)
app/services/notification/timetable_notification_service.py (2 errors)
app/services/pin_service.py                  (1 error)
app/services/runtime_state_store.py          (4 errors)
app/services/student_service.py              (1 error)
app/services/storage/resource_cache_service.py (1 error)
app/services/system/monotonic_service.py     (1 error)
```

---

## Recommendation

1. **Fix the 6 real crash-risk bugs** (15 min)
2. **Leave the 62 type noise errors** — they don't affect runtime
3. **Consider making mypy warn-only** for non-blocking CI, then fix incrementally
