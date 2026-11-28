"""One typed session-time policy instead of seven scattered constants.

Today the codebase has 30/30 (`api/v1/session.py`), 30/0 (`api/v1/faculty.py`),
±3 (`api/v1/board.py`), 10/90 (`ConfigService`), 5/60 (`ScheduleService`
fallback), 120/360 post-close tap windows and a 180-minute absolute cap.
``SessionPolicy`` is the single place these will live as typed tenant settings
(TODO §A); until then the defaults match the most common behaviour.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class SessionPolicy:
    start_grace_minutes: int = 30
    end_grace_minutes: int = 30
    max_session_age_minutes: int = 180

    def __post_init__(self) -> None:
        if self.start_grace_minutes < 0 or self.end_grace_minutes < 0:
            raise ValueError("Session grace windows cannot be negative")
        if self.max_session_age_minutes <= 0:
            raise ValueError("max_session_age_minutes must be positive")
