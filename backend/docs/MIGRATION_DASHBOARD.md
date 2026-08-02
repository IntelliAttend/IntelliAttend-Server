# Gate D — Migration Dashboard

> Updated: After board.py Redis migration + session.py create_session migration.
> Architecture is FROZEN. This dashboard tracks elimination of violations.

---

## Overall Progress

| Metric                     | Previous | Current | Target | Status |
| -------------------------- | -------- | ------- | ------ | ------ |
| Route Migration            | 90%      | 93%     | 100%   | 🟡     |
| Redis Removal (routes)     | 85%      | 95%     | 100%   | 🟡     |
| SQL Removal (routes)       | 78%      | 80%     | 100%   | 🟡     |
| Legacy Service Removal     | 92%      | 96%     | 100%   | 🟡     |
| Architecture Conformance   | 88%      | 92%     | 100%   | 🟡     |

---

## Violation Counts (must reach ZERO)

| Violation                        | Previous | Current | Target | Status |
| -------------------------------- | -------- | ------- | ------ | ------ |
| `redis_client.` outside store    | 129      | 118     | 0      | 🟡     |
| `get_session_factory` in routes  | 97       | 95      | 0      | 🟡     |
| `SessionService` in routes       | 3        | 1       | 0      | 🟡     |
| `ActiveSessionsService` in routes| 4        | 4       | 0      | 🟡     |
| `session_repo` in routes         | 6        | 6       | 0      | 🟡     |
| `IgnitionService` in routes      | 1        | 1       | 0      | 🟡     |

---

## By File — Remaining Violations

### Routes (API layer)

| File              | Redis | SQL | Old Services | Total |
| ----------------- | ----- | --- | ------------ | ----- |
| board.py          | 0     | 22  | 0            | 22    |
| faculty.py        | 0     | 17  | 1            | 18    |
| session.py        | 0     | 0   | 0            | 0     |
| unified_ws.py     | 5     | 9   | 0            | 14    |
| student.py        | 0     | 17  | 0            | 17    |
| user_notifications| 0     | 19  | 0            | 19    |
| auth.py           | 0     | 3   | 0            | 3     |
| deps.py           | 0     | 6   | 0            | 6     |
| device_token.py   | 0     | 3   | 0            | 3     |
| health.py         | 0     | 1   | 0            | 1     |

### Services (business layer)

| File                          | Redis | Status |
| ----------------------------- | ----- | ------ |
| ignition_service.py           | 16    | 🔴 TO DELETE |
| active_sessions_service.py    | 10    | 🔴 TO DELETE |
| auth/active_sessions_service.py| 10   | 🔴 TO DELETE |
| board_config_service.py       | 8     | 🟡 Migrate to BoardRuntime |
| session_recovery.py           | 7     | 🟡 Migrate to RuntimeStateStore |
| monotonic_service.py          | 6     | 🟡 Migrate to RuntimeStateStore |
| period_alert_service.py       | 6     | 🟡 Migrate to RuntimeStateStore |
| hydration_base.py             | 6     | 🟡 Migrate to RuntimeStateStore |
| resource_cache_service.py     | 5     | 🟡 Migrate to RuntimeStateStore |
| timetable_override_cache.py   | 5     | 🟡 Migrate to RuntimeStateStore |

---

## Migration Sequence

### Phase 1: P0 — Route Completion
1. `create_session()` → SessionEngine
2. `board.py` helper functions → BoardRuntime + RuntimeStateStore
3. `unified_ws.py` → RuntimeStateStore

### Phase 2: P1 — Service Elimination
4. ActiveSessionsService → SessionEngine
5. DeviceRepository → add `update()` method
6. ignition_service.py → delete (replaced by IgnitionEngine)

### Phase 3: P2 — Service Layer Migration
7. board_config_service.py → BoardRuntime
8. session_recovery.py → RuntimeStateStore
9. All other services → appropriate engines/stores

### Phase 4: CI Enforcement
10. Architecture conformance tests
11. CI pipeline integration

---

## Exit Criteria (ALL must pass)

- [ ] Zero `redis_client.` outside RuntimeStateStore
- [ ] Zero `get_session_factory` in routes
- [ ] Zero `SessionService` in routes
- [ ] Zero `ActiveSessionsService` anywhere
- [ ] Zero `session_repo` in routes
- [ ] Zero `IgnitionService` anywhere
- [ ] 100% routes use engines/repositories
- [ ] Architecture conformance tests pass
- [ ] CI validates architecture automatically
