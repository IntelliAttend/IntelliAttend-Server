"""
TaskSupervisor — Background task lifecycle management.

Rules:
  1. Every task is registered before start.
  2. Every task handles CancelledError gracefully.
  3. Every task has a recovery loop (crash → restart after backoff).
  4. Every task is health-checked.
  5. Every task is idempotent (restart has no side effects).
"""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

logger = logging.getLogger(__name__)

TASK_RESTART_BACKOFF_INITIAL = 5
TASK_RESTART_BACKOFF_MAX = 300
TASK_STOP_TIMEOUT = 10


@dataclass
class TaskEntry:
    name: str
    coroutine: Callable[[], Awaitable[Any]]
    interval: int | None = None
    owner: str = ""
    task: asyncio.Task | None = None
    last_run: float | None = None
    crash_count: int = 0
    status: str = "REGISTERED"
    _stopping: bool = field(default=False, repr=False)


class RuntimeSupervisor:
    """Manages all background tasks with proper lifecycle."""

    def __init__(self):
        self._tasks: dict[str, TaskEntry] = {}

    def register(
        self,
        name: str,
        coroutine: Callable[[], Awaitable[Any]],
        interval: int | None = None,
        owner: str = "",
    ) -> None:
        """Register a task. interval=None means continuous loop."""
        if name in self._tasks:
            logger.warning("TaskSupervisor: task '%s' already registered, skipping", name)
            return
        self._tasks[name] = TaskEntry(
            name=name,
            coroutine=coroutine,
            interval=interval,
            owner=owner,
        )
        logger.info(
            "TaskSupervisor: registered task '%s' (owner=%s, interval=%s)", name, owner, interval
        )

    async def start_all(self) -> None:
        """Start all registered tasks as asyncio.Task objects."""
        for name, entry in self._tasks.items():
            if entry.task is not None and not entry.task.done():
                continue
            entry._stopping = False
            entry.task = asyncio.create_task(self._run_task(entry), name=f"task:{name}")
            entry.status = "RUNNING"
            logger.info("TaskSupervisor: started task '%s'", name)

    async def stop_all(self) -> None:
        """Cancel all tasks, await completion with timeout."""
        tasks_to_cancel = []
        for name, entry in self._tasks.items():
            if entry.task is not None and not entry.task.done():
                entry._stopping = True
                entry.task.cancel()
                tasks_to_cancel.append((name, entry.task))

        if tasks_to_cancel:
            logger.info("TaskSupervisor: cancelling %d tasks...", len(tasks_to_cancel))
            results = await asyncio.gather(
                *[t for _, t in tasks_to_cancel],
                return_exceptions=True,
            )
            for (name, _), result in zip(tasks_to_cancel, results):
                if isinstance(result, asyncio.CancelledError):
                    self._tasks[name].status = "STOPPED"
                elif isinstance(result, Exception):
                    self._tasks[name].status = "CRASHED"
                    logger.error(
                        "TaskSupervisor: task '%s' raised %s during shutdown", name, result
                    )
                else:
                    self._tasks[name].status = "STOPPED"
            logger.info("TaskSupervisor: all tasks stopped")

    async def _run_task(self, entry: TaskEntry) -> None:
        """Run a task with recovery loop."""
        backoff = TASK_RESTART_BACKOFF_INITIAL
        while not entry._stopping:
            try:
                entry.last_run = time.monotonic()
                if entry.interval is not None:
                    await entry.coroutine()
                    await asyncio.sleep(entry.interval)
                else:
                    await entry.coroutine()
                    break
            except asyncio.CancelledError:
                entry.status = "STOPPED"
                return
            except Exception as e:
                entry.crash_count += 1
                entry.status = "CRASHED"
                logger.error(
                    "TaskSupervisor: task '%s' crashed (count=%d): %s",
                    entry.name,
                    entry.crash_count,
                    e,
                )
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, TASK_RESTART_BACKOFF_MAX)
                entry.status = "RUNNING"
                logger.info("TaskSupervisor: restarting task '%s' after backoff", entry.name)

    async def health_check(self) -> dict[str, dict[str, Any]]:
        """Return status of all registered tasks."""
        result = {}
        for name, entry in self._tasks.items():
            is_running = entry.task is not None and not entry.task.done()
            result[name] = {
                "status": entry.status if not is_running else "RUNNING",
                "owner": entry.owner,
                "interval": entry.interval,
                "crash_count": entry.crash_count,
                "last_run": datetime.fromtimestamp(entry.last_run, UTC).isoformat()
                if entry.last_run
                else None,
            }
        return result

    def get_task_status(self, name: str) -> dict[str, Any] | None:
        """Return status of a specific task."""
        entry = self._tasks.get(name)
        if not entry:
            return None
        is_running = entry.task is not None and not entry.task.done()
        return {
            "status": entry.status if not is_running else "RUNNING",
            "owner": entry.owner,
            "interval": entry.interval,
            "crash_count": entry.crash_count,
            "last_run": datetime.fromtimestamp(entry.last_run, UTC).isoformat()
            if entry.last_run
            else None,
        }

    @property
    def task_count(self) -> int:
        """Number of registered tasks."""
        return len(self._tasks)


# Module-level singleton
supervisor = RuntimeSupervisor()
