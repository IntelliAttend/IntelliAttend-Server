# ADR-002: Session Is the Central Aggregate

> **Date:** 2026-08-01
> **Status:** Accepted
> **Deciders:** Architecture review

---

## Context

Before this decision, attendance was the center of the system:

```
Attendance
      ↓
Session
```

This caused confusion: what happens if there's attendance without a session?

## Decision

**Session is the central aggregate. Everything flows from it.**

```
OTP → Session → Attendance → Analytics
```

- A classroom exists because a session exists.
- Attendance only exists inside a session.
- Board binding is per-session.
- OTP verification creates a session.

## Consequences

### Positive

- Clear ownership: SessionEngine is the authority
- No orphaned attendance records
- Session lifecycle is deterministic

### Negative

- Session creation is now a prerequisite for everything
- More complex startup flow (OTP → verify → session active)

### Risks

- If SessionEngine fails, nothing works (single point of failure for session creation)

## Alternatives Considered

| Option | Pros | Cons | Why Not |
|---|---|---|---|
| Attendance as center | Simple marking | Orphaned records, unclear lifecycle | Wrong abstraction |
| Session + Attendance co-equal | Flexible | Ambiguous ownership | Confusion about who owns what |

## Migration Plan

N/A — this is a foundational decision.

## References

- `app/services/session_engine.py` — session lifecycle
- `IntelliAttend-TARGET-STATE-DESIGN.md` — session state machine
