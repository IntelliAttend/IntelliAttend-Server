"""
Repository Interfaces — Abstract contracts for data access.

Engines depend on interfaces, not concrete implementations.
This enables:
  - Mock repositories for testing
  - Swapping PostgreSQL for another DB without changing engines
  - Clear boundary between business logic and persistence

Dependency Rule:
  Engine → Interface → Repository → Database
  Never: Engine → Repository → Database (skips the contract)
"""

from typing import Any, Protocol, runtime_checkable

# ── Session Repository Interface ──────────────────────────────────────


@runtime_checkable
class ISessionRepository(Protocol):
    """Contract for session data access."""

    async def get_by_id(self, session_id: str) -> Any | None: ...

    async def create(self, data: dict) -> Any: ...

    async def update(self, instance: Any) -> Any: ...

    async def find_many(
        self,
        filters: dict[str, Any] | None = None,
        limit: int | None = None,
        order_by: str | None = None,
        descending: bool = False,
    ) -> list[Any]: ...

    async def find_one(self, **filters: Any) -> Any | None: ...

    async def get_total_present_count(self, session_id: str) -> int: ...

    async def get_roster_count(self, session_id: str) -> int: ...


# ── Attendance Repository Interface ───────────────────────────────────


@runtime_checkable
class IAttendanceRepository(Protocol):
    """Contract for attendance record data access."""

    async def create_attendance_record_pg(
        self,
        session_id: str,
        student_id: str,
        status: str = "present",
        confidence_score: float = 1.0,
        device_id: str | None = None,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> int | None: ...

    async def get_student_attendance_for_session(
        self, student_id: str, session_id: str
    ) -> dict[str, Any] | None: ...

    async def get_session_attendance_list(self, session_id: str) -> list[dict[str, Any]]: ...


# ── User Repository Interface ─────────────────────────────────────────


@runtime_checkable
class IUserRepository(Protocol):
    """Contract for user data access."""

    async def get_by_id(self, user_id: str) -> Any | None: ...

    async def get_user_by_firebase_uid(self, uid: str) -> Any | None: ...

    async def get_user_by_firebase_uid_and_institution(self, uid: str, institution_id: str) -> Any | None: ...

    async def get_users_by_firebase_uid(self, uid: str) -> list[Any]: ...

    async def get_user_by_email_and_institution(self, email: str, institution_id: str) -> Any | None: ...

    async def get_users_by_email(self, email: str) -> list[Any]: ...


# ── Enrollment Repository Interface ───────────────────────────────────


@runtime_checkable
class IEnrollmentRepository(Protocol):
    """Contract for enrollment data access."""

    async def get_students_by_section(self, section_id: str) -> list[Any]: ...

    async def get_roster_count(self, section_id: str) -> int: ...
