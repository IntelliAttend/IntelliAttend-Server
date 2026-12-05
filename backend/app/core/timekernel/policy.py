"""One typed session-time policy instead of scattered grace constants.

The codebase used to carry 30/30 (`api/v1/session.py`), 120 (closed-session
submit in `api/v1/board.py`) and 360 (offline replay in `board_mark_service.py`)
as separate magic numbers. They now live here as named, configurable fields.

Two distinct decisions must not be confused:

* **Which period/exam is active** — a strict, half-open ``[start, end)``
  selection. It never uses grace. Use :meth:`SessionPolicy.strict` for it.
* **May a submission for a specific session be accepted** — that is the only
  place grace applies, and it is always scoped to a session id, never used to
  guess the running period.
"""

from __future__ import annotations

from dataclasses import dataclass, replace


@dataclass(frozen=True)
class SessionPolicy:
    # Grace before a slot starts / after it ends for a *live* submission.
    start_grace_minutes: int = 30
    end_grace_minutes: int = 30
    # Late submission to an already-closed session (scoped to its session id).
    closed_session_grace_minutes: int = 120
    # Acceptance window for offline SmartBoard replay (scoped to a session id).
    offline_sync_grace_minutes: int = 360
    # Absolute cap for an active session regardless of its slot.
    max_session_age_minutes: int = 180

    def __post_init__(self) -> None:
        for field_name in (
            "start_grace_minutes",
            "end_grace_minutes",
            "closed_session_grace_minutes",
            "offline_sync_grace_minutes",
        ):
            if getattr(self, field_name) < 0:
                raise ValueError(f"{field_name} cannot be negative")
        if self.max_session_age_minutes <= 0:
            raise ValueError("max_session_age_minutes must be positive")

    @classmethod
    def strict(cls) -> SessionPolicy:
        """Policy for 'which period/exam is running' — no grace at all."""
        return cls(
            start_grace_minutes=0,
            end_grace_minutes=0,
            closed_session_grace_minutes=0,
            offline_sync_grace_minutes=0,
        )

    @classmethod
    def from_settings(cls) -> SessionPolicy:
        """Build the policy from environment configuration."""
        from app.core.config import settings

        return cls(
            start_grace_minutes=settings.SESSION_START_GRACE_MINUTES,
            end_grace_minutes=settings.SESSION_END_GRACE_MINUTES,
            closed_session_grace_minutes=settings.SESSION_CLOSED_GRACE_MINUTES,
            offline_sync_grace_minutes=settings.SESSION_OFFLINE_SYNC_GRACE_MINUTES,
            max_session_age_minutes=settings.ACTIVE_SESSION_MAX_AGE_MINUTES,
        )

    def for_submission(self, end_grace_minutes: int | None = None) -> SessionPolicy:
        """Override the live end grace (legacy callers pass ``grace_minutes``)."""
        if end_grace_minutes is None:
            return self
        return replace(self, end_grace_minutes=end_grace_minutes)


def session_time_policy() -> SessionPolicy:
    """Configured policy for the current process."""
    return SessionPolicy.from_settings()
