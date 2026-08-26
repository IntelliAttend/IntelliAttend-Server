# ADR-005: Repository Interfaces for Testability

> **Date:** 2026-08-01
> **Status:** Accepted
> **Deciders:** Architecture review

---

## Context

Engines depend on data access. Without interfaces, engines are tightly coupled to PostgreSQL, making testing difficult and database migration impossible.

## Decision

**Engines depend on repository interfaces (Protocol), not concrete implementations.**

- `ISessionRepository` — session data access
- `IAttendanceRepository` — attendance record data access
- `IUserRepository` — user data access
- `IEnrollmentRepository` — enrollment data access

Concrete repositories implement these interfaces. Engines import only the interface.

## Consequences

### Positive

- Mock repositories for unit testing (no database required)
- Swap PostgreSQL for another DB without changing engine code
- Clear boundary between business logic and persistence

### Negative

- Slightly more code (interface definitions)
- Protocol classes have runtime overhead (negligible)

### Risks

- If interfaces drift from implementations, tests may pass but production fails

## Alternatives Considered

| Option | Pros | Cons | Why Not |
|---|---|---|---|
| Direct repository imports | Simple | Tightly coupled, hard to test | Doesn't scale |
| ABC (abstract base class) | Enforced contract | Runtime overhead, inheritance complexity | Protocol is lighter |
| Dependency injection framework | Full control | Massive complexity overhead | Over-engineered |

## Migration Plan

N/A — this is a foundational decision.

## References

- `app/repositories/interfaces.py` — interface definitions
- `app/repositories/` — concrete implementations
