# ADR-004: EventBus for Cross-Cutting Concerns

> **Date:** 2026-08-01
> **Status:** Accepted
> **Deciders:** Architecture review

---

## Context

As the system grows, multiple modules need to react to the same events (e.g., attendance submitted → notification, analytics, audit). Without an event system, each new module requires modifying the source engine.

## Decision

**Use a lightweight EventBus for domain events.**

- Events are fire-and-forget (no return values)
- Events carry payloads, not commands
- Engines emit events; listeners react
- No event persistence (in-memory only)

## Consequences

### Positive

- Adding new modules (notifications, analytics, AI) doesn't modify existing engines
- Clear separation between business logic and side effects
- Testable: mock EventBus to isolate engine behavior

### Negative

- In-memory only — events lost on server restart
- Synchronous by default (async listeners add complexity)
- No event replay or ordering guarantees

### Risks

- If EventBus becomes a bottleneck, performance degrades
- If events carry secrets, they may leak to unintended listeners

## Alternatives Considered

| Option | Pros | Cons | Why Not |
|---|---|---|---|
| Direct function calls | Simple | Tight coupling, no extensibility | Doesn't scale |
| Redis PubSub | Durable, cross-process | Overkill for in-process events | Complexity without benefit |
| Kafka/RabbitMQ | Durable, ordered, replayable | Massive complexity overhead | Too early for this scale |

## Migration Plan

N/A — this is a foundational decision.

## References

- `app/core/events.py` — EventBus implementation
- `IntelliAttend-ARCHITECTURE-GOVERNANCE.md` — domain event registry
