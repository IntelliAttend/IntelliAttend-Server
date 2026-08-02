# ADR-001: Redis Is Ephemeral, PostgreSQL Is Authoritative

> **Date:** 2026-08-01
> **Status:** Accepted
> **Deciders:** Architecture review

---

## Context

The system needs both fast runtime state (session state, OTPs, board bindings) and durable persistence (attendance records, session history). We need to decide which data lives where.

## Decision

**Redis is ephemeral. PostgreSQL is authoritative.**

- Redis holds runtime state: session state, OTP auth, board bindings, present counts, active session IDs.
- PostgreSQL holds durable state: sessions, attendance records, users, enrollments.
- If Redis is deleted completely, the system recovers from PostgreSQL (except OTPs, which are re-generated).

## Consequences

### Positive

- Simple mental model: Redis = fast + temporary, PostgreSQL = slow + permanent
- Recovery is deterministic: rebuild from PostgreSQL
- No data loss for attendance records

### Negative

- OTPs cannot survive Redis loss (acceptable — re-generation is trivial)
- Some state must be rebuilt on Redis restart (session state, present counts)

### Risks

- If a new Redis key is added without recovery strategy, it may be lost permanently

## Alternatives Considered

| Option | Pros | Cons | Why Not |
|---|---|---|---|
| Redis for everything | Fast reads/writes | Data loss on restart | Unacceptable for attendance |
| PostgreSQL for everything | Durable | Slow for runtime state | High latency for real-time operations |
| Dual-write (Redis + PG) | Consistent | Complexity, race conditions | Over-engineered for this scale |

## Migration Plan

N/A — this is a foundational decision, not a migration.

## References

- `app/services/runtime_state_store.py` — Redis owner
- `app/repositories/` — PostgreSQL owner
- `IntelliAttend-STATE-OWNERSHIP-MATRIX.md` — full key inventory
