"""
SequenceIntegrityService — guard against PostgreSQL sequence desync.

PostgreSQL sequences do NOT rewind when rows are deleted, and are NOT
advanced when rows are inserted with explicit primary keys (seed/import
scripts). If a sequence lags behind MAX(id), the next inserts collide on
the primary key and fail — which previously caused SILENT attendance data
loss on SmartBoard submissions (the per-student failures were logged as
WARNING but the endpoint still returned HTTP 200).

This service:
  1. Runs a check at startup (fast path, single query).
  2. Registers a periodic task with TaskSupervisor to auto-repair any
     desync and surface a WARNING if it recurs.
"""

import logging
from collections.abc import Awaitable, Callable

logger = logging.getLogger(__name__)

_CHECK_INTERVAL_SECONDS = 900  # 15 minutes


async def _check_attendance_records_sequence() -> bool:
    """Compare the attendance_records id sequence against MAX(id).

    Returns True if the sequence was behind and has been repaired.
    """
    from sqlalchemy import text

    from app.repositories.attendance_repository import AttendanceRepository

    return await AttendanceRepository().ensure_sequence_ahead()


async def run_startup_check() -> None:
    """One-shot integrity check invoked during app lifespan startup."""
    try:
        repaired = await _check_attendance_records_sequence()
        if repaired:
            logger.warning(
                "SequenceIntegrity: attendance_records_id_seq was behind MAX(id) "
                "at startup and was re-synced. Attendance inserts are now safe."
            )
        else:
            logger.info("SequenceIntegrity: attendance_records_id_seq is in sync")
    except Exception as e:
        logger.error("SequenceIntegrity: startup check failed: %s", e)


async def run_periodic_check() -> None:
    """Periodic integrity sweep (registered with TaskSupervisor)."""
    try:
        repaired = await _check_attendance_records_sequence()
        if repaired:
            logger.warning(
                "SequenceIntegrity: attendance_records_id_seq desync detected and "
                "auto-repaired during periodic sweep. A seed/import script likely "
                "inserted explicit ids without advancing the sequence."
            )
    except Exception as e:
        logger.error("SequenceIntegrity: periodic check failed: %s", e)


def register_tasks(supervisor: object) -> None:
    """Register the periodic sweep with TaskSupervisor (duck-typed for DI)."""
    if not hasattr(supervisor, "register"):
        logger.warning("SequenceIntegrity: supervisor has no register() — skipping task")
        return
    supervisor.register(
        "sequence_integrity",
        run_periodic_check,
        interval=_CHECK_INTERVAL_SECONDS,
        owner="SequenceIntegrityService",
    )


__all__: list[str] = [
    "run_startup_check",
    "run_periodic_check",
    "register_tasks",
    "Callable",
    "Awaitable",
]
