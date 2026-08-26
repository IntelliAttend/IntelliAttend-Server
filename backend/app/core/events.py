"""
EventBus — Lightweight synchronous domain event system.

Events are fire-and-forget. Listeners are called in registration order.
No async, no queues, no persistence. Just function calls.

Usage:
    from app.core.events import event_bus

    # Register a listener
    event_bus.on("SessionCreated", my_handler)

    # Emit an event
    await event_bus.emit("SessionCreated", {"session_id": "abc", "faculty_id": "fac1"})
"""

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

logger = logging.getLogger(__name__)

# Type alias for event handlers
EventHandler = Callable[[dict], Awaitable[None]]


@dataclass
class DomainEvent:
    """A domain event with metadata."""

    name: str
    payload: dict
    timestamp: str = field(default_factory=lambda: datetime.now(UTC).isoformat())
    source: str = ""


class EventBus:
    """Lightweight synchronous domain event bus.

    Rules:
      1. Events are fire-and-forget. No return values.
      2. Listeners are called in registration order.
      3. If a listener raises, it is logged but does not affect other listeners.
      4. No async queues. Handlers are awaited sequentially.
    """

    def __init__(self):
        self._listeners: dict[str, list[EventHandler]] = {}

    def on(self, event_name: str, handler: EventHandler) -> None:
        """Register a listener for an event."""
        if event_name not in self._listeners:
            self._listeners[event_name] = []
        self._listeners[event_name].append(handler)

    def off(self, event_name: str, handler: EventHandler) -> None:
        """Unregister a listener."""
        if event_name in self._listeners:
            self._listeners[event_name] = [h for h in self._listeners[event_name] if h != handler]

    async def emit(self, event_name: str, payload: dict, source: str = "") -> None:
        """Emit a domain event. All listeners are called sequentially."""
        _event = DomainEvent(name=event_name, payload=payload, source=source)
        handlers = self._listeners.get(event_name, [])

        for handler in handlers:
            try:
                await handler(payload)
            except Exception as e:
                logger.error(
                    "EventBus: handler %s for event %s failed: %s",
                    handler.__name__,
                    event_name,
                    e,
                )

    def listener_count(self, event_name: str) -> int:
        """Return number of listeners for an event."""
        return len(self._listeners.get(event_name, []))

    def event_names(self) -> list[str]:
        """Return all registered event names."""
        return list(self._listeners.keys())


# Module-level singleton
event_bus = EventBus()


# ── Domain Event Names ────────────────────────────────────────────────
# Central registry of all event names. Import from here to avoid typos.


class Events:
    SESSION_CREATED = "SessionCreated"
    SESSION_TRANSITIONED = "SessionTransitioned"
    SESSION_ENDED = "SessionEnded"
    OTP_GENERATED = "OTPGenerated"
    OTP_VERIFIED = "OTPVerified"
    OTP_FAILED = "OTPFailed"
    ATTENDANCE_MARKED = "AttendanceMarked"
    ATTENDANCE_SUBMITTED = "AttendanceSubmitted"
    ATTENDANCE_CORRECTED = "AttendanceCorrected"
    BOARD_CONNECTED = "BoardConnected"
    BOARD_DISCONNECTED = "BoardDisconnected"
    BOARD_STALE = "BoardStale"
    ROSTER_HYDRATED = "RosterHydrated"
