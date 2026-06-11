"""
Server Clock Quality Monitor.

Periodically samples time.time() and time.monotonic(), comparing their deltas
to detect NTP-induced jumps in the wall clock.  When the wall clock jumps
relative to the monotonic clock, all monotonic-drift verification that uses
wall-clock timestamps becomes unreliable.

This monitor:
  1. Runs a background asyncio task every SAMPLE_INTERVAL seconds.
  2. Logs a warning when an NTP jump > NTP_JUMP_WARN_THRESHOLD_MS is detected.
  3. Maintains a ring buffer of recent deltas for health-check queries.
  4. Exposes a snapshot via get_snapshot() for metrics / health endpoints.
"""

import logging
import time
from collections import deque

logger = logging.getLogger(__name__)

SAMPLE_INTERVAL_SECONDS = 60
RING_BUFFER_SIZE = 30
NTP_JUMP_WARN_THRESHOLD_MS = 100
NTP_JUMP_CRITICAL_THRESHOLD_MS = 1000


class ServerClockMonitor:

    def __init__(self) -> None:
        self._wall_time: float = 0.0
        self._mono_time: float = 0.0
        self._samples: deque[float] = deque(maxlen=RING_BUFFER_SIZE)
        self._jump_samples: deque[float] = deque(maxlen=RING_BUFFER_SIZE)
        self._max_jump_ms: float = 0.0
        self._total_jumps: int = 0
        self._sample_count: int = 0
        self._running = False

    @property
    def is_running(self) -> bool:
        return self._running

    async def sample(self) -> None:
        now_wall = time.time()
        now_mono = time.monotonic()

        if self._sample_count == 0:
            self._wall_time = now_wall
            self._mono_time = now_mono
            self._sample_count = 1
            return

        elapsed_wall = now_wall - self._wall_time
        elapsed_mono = now_mono - self._mono_time
        jump_ms = abs(elapsed_wall - elapsed_mono) * 1000

        self._samples.append(jump_ms)
        self._wall_time = now_wall
        self._mono_time = now_mono
        self._sample_count += 1

        if jump_ms > NTP_JUMP_WARN_THRESHOLD_MS:
            self._jump_samples.append(jump_ms)
            self._total_jumps += 1
            if jump_ms > self._max_jump_ms:
                self._max_jump_ms = jump_ms

            if jump_ms > NTP_JUMP_CRITICAL_THRESHOLD_MS:
                logger.critical(
                    "Server clock CRITICAL NTP jump detected: %.0fms "
                    "(wall=%.3fs mono=%.3s)",
                    jump_ms, elapsed_wall, elapsed_mono,
                )
            else:
                logger.warning(
                    "Server clock NTP jump detected: %.0fms "
                    "(wall=%.3fs mono=%.3fs)",
                    jump_ms, elapsed_wall, elapsed_mono,
                )

    def get_snapshot(self) -> dict:
        recent = list(self._samples) if self._samples else [0.0]
        recent_jumps = list(self._jump_samples) if self._jump_samples else []
        return {
            "sample_count": self._sample_count,
            "max_jump_ms": round(self._max_jump_ms, 1),
            "total_jumps_detected": self._total_jumps,
            "mean_jump_ms": round(sum(recent) / len(recent), 1) if recent else 0.0,
            "last_jump_ms": round(recent[-1], 1) if recent else 0.0,
            "recent_jumps_ms": [round(j, 1) for j in recent_jumps[-5:]],
            "status": "healthy" if self._max_jump_ms < NTP_JUMP_WARN_THRESHOLD_MS
                      else "degraded" if self._max_jump_ms < NTP_JUMP_CRITICAL_THRESHOLD_MS
                      else "unhealthy",
        }


clock_monitor = ServerClockMonitor()


async def clock_monitor_loop() -> None:
    """Background asyncio task -- run via app lifespan."""
    clock_monitor._running = True
    try:
        while True:
            await clock_monitor.sample()
            await __import__("asyncio").sleep(SAMPLE_INTERVAL_SECONDS)
    except __import__("asyncio").CancelledError:
        pass
    finally:
        clock_monitor._running = False
