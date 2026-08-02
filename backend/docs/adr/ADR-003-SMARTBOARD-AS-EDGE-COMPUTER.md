# ADR-003: SmartBoard Is an Edge Computer

> **Date:** 2026-08-01
> **Status:** Accepted
> **Deciders:** Architecture review

---

## Context

SmartBoards were initially designed as thin clients that required network connectivity to function. This caused problems when the network was unreliable.

## Decision

**SmartBoard is an edge computer that operates offline.**

- SmartBoard knows: room ID, timetable, roster (hydrated on session start)
- SmartBoard can: render attendance UI, mark students locally, queue marks for sync
- SmartBoard does NOT: require network to render UI or mark students
- On reconnect: SmartBoard syncs local marks to server via `/sync-marks`

## Consequences

### Positive

- Zero downtime for teachers during network outages
- Attendance marking continues regardless of connectivity
- Board can render roster from local cache

### Negative

- More complex board state management
- Must handle offline/online transitions gracefully
- Local marks must be durable until acknowledged

### Risks

- If board crashes before sync, local marks are lost
- Deterministic session IDs required for offline session creation

## Alternatives Considered

| Option | Pros | Cons | Why Not |
|---|---|---|---|
| Thin client (network required) | Simple | Offline = broken | Unacceptable for schools |
| Hybrid (online primary, offline fallback) | Flexible | Complexity without clear benefit | Over-engineered |

## Migration Plan

N/A — this is a foundational decision.

## References

- `app/services/board_runtime.py` — board management
- `IntelliAttend-SmartBoard/` — Flutter app
- `IntelliAttend-TARGET-STATE-DESIGN.md` — offline sync flow
