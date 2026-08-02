"""
Performance Testing Framework — Shared Fixtures and Utilities

Gate F: Performance & Reliability Certification
"""

import asyncio
import statistics
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

import pytest


@dataclass
class LatencyResult:
    """Result of a latency measurement."""
    endpoint: str
    iterations: int
    latencies: List[float] = field(default_factory=list)
    target_p50: float = 0.0
    target_p95: float = 0.0
    target_p99: float = 0.0

    @property
    def p50(self) -> float:
        if not self.latencies:
            return 0.0
        return statistics.median(self.latencies)

    @property
    def p95(self) -> float:
        if not self.latencies:
            return 0.0
        sorted_latencies = sorted(self.latencies)
        index = int(len(sorted_latencies) * 0.95)
        return sorted_latencies[min(index, len(sorted_latencies) - 1)]

    @property
    def p99(self) -> float:
        if not self.latencies:
            return 0.0
        sorted_latencies = sorted(self.latencies)
        index = int(len(sorted_latencies) * 0.99)
        return sorted_latencies[min(index, len(sorted_latencies) - 1)]

    @property
    def min_latency(self) -> float:
        return min(self.latencies) if self.latencies else 0.0

    @property
    def max_latency(self) -> float:
        return max(self.latencies) if self.latencies else 0.0

    @property
    def mean(self) -> float:
        return statistics.mean(self.latencies) if self.latencies else 0.0

    @property
    def stdev(self) -> float:
        return statistics.stdev(self.latencies) if len(self.latencies) > 1 else 0.0

    @property
    def passes_p50(self) -> bool:
        return self.p50 <= self.target_p50 if self.target_p50 > 0 else True

    @property
    def passes_p95(self) -> bool:
        return self.p95 <= self.target_p95 if self.target_p95 > 0 else True

    @property
    def passes_p99(self) -> bool:
        return self.p99 <= self.target_p99 if self.target_p99 > 0 else True

    @property
    def overall_pass(self) -> bool:
        return self.passes_p50 and self.passes_p95 and self.passes_p99

    def to_dict(self) -> Dict[str, Any]:
        return {
            "endpoint": self.endpoint,
            "iterations": self.iterations,
            "p50_ms": round(self.p50 * 1000, 2),
            "p95_ms": round(self.p95 * 1000, 2),
            "p99_ms": round(self.p99 * 1000, 2),
            "min_ms": round(self.min_latency * 1000, 2),
            "max_ms": round(self.max_latency * 1000, 2),
            "mean_ms": round(self.mean * 1000, 2),
            "stdev_ms": round(self.stdev * 1000, 2),
            "target_p50_ms": round(self.target_p50 * 1000, 2),
            "target_p95_ms": round(self.target_p95 * 1000, 2),
            "target_p99_ms": round(self.target_p99 * 1000, 2),
            "passes_p50": self.passes_p50,
            "passes_p95": self.passes_p95,
            "passes_p99": self.passes_p99,
            "overall_pass": self.overall_pass,
        }


@dataclass
class RuntimeMetrics:
    """Runtime metrics snapshot."""
    timestamp: float
    redis_get_ms: float = 0.0
    redis_set_ms: float = 0.0
    redis_pipeline_ms: float = 0.0
    redis_memory_bytes: int = 0
    redis_fragmentation_ratio: float = 0.0
    postgres_query_ms: float = 0.0
    postgres_connections: int = 0
    postgres_transactions_per_sec: float = 0.0
    postgres_lock_waits: int = 0
    websocket_broadcast_ms: float = 0.0
    websocket_reconnect_ms: float = 0.0
    websocket_connections: int = 0
    cpu_percent: float = 0.0
    memory_percent: float = 0.0
    memory_bytes: int = 0
    disk_io_read_bytes: int = 0
    disk_io_write_bytes: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "timestamp": self.timestamp,
            "redis": {
                "get_ms": round(self.redis_get_ms * 1000, 2),
                "set_ms": round(self.redis_set_ms * 1000, 2),
                "pipeline_ms": round(self.redis_pipeline_ms * 1000, 2),
                "memory_bytes": self.redis_memory_bytes,
                "fragmentation_ratio": self.redis_fragmentation_ratio,
            },
            "postgres": {
                "query_ms": round(self.postgres_query_ms * 1000, 2),
                "connections": self.postgres_connections,
                "transactions_per_sec": self.postgres_transactions_per_sec,
                "lock_waits": self.postgres_lock_waits,
            },
            "websocket": {
                "broadcast_ms": round(self.websocket_broadcast_ms * 1000, 2),
                "reconnect_ms": round(self.websocket_reconnect_ms * 1000, 2),
                "connections": self.websocket_connections,
            },
            "system": {
                "cpu_percent": self.cpu_percent,
                "memory_percent": self.memory_percent,
                "memory_bytes": self.memory_bytes,
                "disk_io_read_bytes": self.disk_io_read_bytes,
                "disk_io_write_bytes": self.disk_io_write_bytes,
            },
        }


class LatencyProfiler:
    """Profile latency of async operations."""

    def __init__(self):
        self.results: List[LatencyResult] = []

    async def measure(
        self,
        endpoint: str,
        operation: Callable,
        target_p50: float = 0.0,
        target_p95: float = 0.0,
        target_p99: float = 0.0,
        iterations: int = 100,
        warmup: int = 10,
        *args,
        **kwargs,
    ) -> LatencyResult:
        """Measure latency of an async operation."""
        result = LatencyResult(
            endpoint=endpoint,
            iterations=iterations,
            target_p50=target_p50,
            target_p95=target_p95,
            target_p99=target_p99,
        )

        # Warmup
        for _ in range(warmup):
            try:
                await operation(*args, **kwargs)
            except Exception:
                pass

        # Measure
        for _ in range(iterations):
            start = time.perf_counter()
            try:
                await operation(*args, **kwargs)
                end = time.perf_counter()
                result.latencies.append(end - start)
            except Exception:
                end = time.perf_counter()
                result.latencies.append(end - start)

        self.results.append(result)
        return result

    def get_summary(self) -> Dict[str, Any]:
        """Get summary of all measurements."""
        return {
            "total_endpoints": len(self.results),
            "passed": sum(1 for r in self.results if r.overall_pass),
            "failed": sum(1 for r in self.results if not r.overall_pass),
            "results": [r.to_dict() for r in self.results],
        }


class RuntimeProfiler:
    """Profile runtime metrics."""

    def __init__(self):
        self.snapshots: List[RuntimeMetrics] = []

    async def capture_snapshot(self) -> RuntimeMetrics:
        """Capture current runtime metrics."""
        metrics = RuntimeMetrics(timestamp=time.time())

        # Redis metrics
        try:
            from app.core.redis import redis_client

            if redis_client:
                start = time.perf_counter()
                await redis_client.get("test:key")
                metrics.redis_get_ms = time.perf_counter() - start

                start = time.perf_counter()
                await redis_client.set("test:key", "test:value", ex=1)
                metrics.redis_set_ms = time.perf_counter() - start

                start = time.perf_counter()
                pipe = redis_client.pipeline()
                for i in range(100):
                    pipe.get(f"test:key:{i}")
                await pipe.execute()
                metrics.redis_pipeline_ms = time.perf_counter() - start

                info = await redis_client.info("memory")
                metrics.redis_memory_bytes = info.get("used_memory", 0)
                metrics.redis_fragmentation_ratio = info.get(
                    "mem_fragmentation_ratio", 0.0
                )
        except Exception:
            pass

        # PostgreSQL metrics
        try:
            from app.core.database import async_engine

            if async_engine:
                start = time.perf_counter()
                async with async_engine.connect() as conn:
                    await conn.execute("SELECT 1")
                metrics.postgres_query_ms = time.perf_counter() - start

                pool = async_engine.pool
                metrics.postgres_connections = pool.checkedout()
        except Exception:
            pass

        # System metrics
        try:
            import psutil

            metrics.cpu_percent = psutil.cpu_percent(interval=0.1)
            mem = psutil.virtual_memory()
            metrics.memory_percent = mem.percent
            metrics.memory_bytes = mem.used

            disk_io = psutil.disk_io_counters()
            if disk_io:
                metrics.disk_io_read_bytes = disk_io.read_bytes
                metrics.disk_io_write_bytes = disk_io.write_bytes
        except ImportError:
            pass

        self.snapshots.append(metrics)
        return metrics

    def get_summary(self) -> Dict[str, Any]:
        """Get summary of all snapshots."""
        if not self.snapshots:
            return {"snapshots": 0}

        redis_gets = [s.redis_get_ms for s in self.snapshots if s.redis_get_ms > 0]
        redis_sets = [s.redis_set_ms for s in self.snapshots if s.redis_set_ms > 0]
        cpu_values = [s.cpu_percent for s in self.snapshots if s.cpu_percent > 0]
        memory_values = [
            s.memory_percent for s in self.snapshots if s.memory_percent > 0
        ]

        return {
            "snapshots": len(self.snapshots),
            "duration_seconds": self.snapshots[-1].timestamp - self.snapshots[0].timestamp,
            "redis": {
                "get_avg_ms": round(statistics.mean(redis_gets) * 1000, 2) if redis_gets else 0,
                "get_max_ms": round(max(redis_gets) * 1000, 2) if redis_gets else 0,
                "set_avg_ms": round(statistics.mean(redis_sets) * 1000, 2) if redis_sets else 0,
                "set_max_ms": round(max(redis_sets) * 1000, 2) if redis_sets else 0,
            },
            "system": {
                "cpu_avg": round(statistics.mean(cpu_values), 2) if cpu_values else 0,
                "cpu_max": round(max(cpu_values), 2) if cpu_values else 0,
                "memory_avg": round(statistics.mean(memory_values), 2) if memory_values else 0,
                "memory_max": round(max(memory_values), 2) if memory_values else 0,
            },
        }


# Shared fixtures
@pytest.fixture
def latency_profiler():
    """Latency profiler fixture."""
    return LatencyProfiler()


@pytest.fixture
def runtime_profiler():
    """Runtime profiler fixture."""
    return RuntimeProfiler()


@pytest.fixture
def measure_api():
    """Convenience fixture for measuring API latency."""

    async def _measure(endpoint: str, operation: Callable, **kwargs) -> LatencyResult:
        profiler = LatencyProfiler()
        return await profiler.measure(endpoint, operation, **kwargs)

    return _measure
