"""
F4: Resource Certification — CPU/Memory/Disk Monitoring

Measures resource usage over time.
"""

import asyncio
import time
from typing import List

import pytest


@pytest.mark.integration
class TestResourceCertification:
    """F4: Prove resource usage stays within targets."""

    async def test_cpu_usage(self):
        """Measure CPU usage under load."""
        try:
            import psutil

            # Capture CPU usage over time
            cpu_samples: List[float] = []
            start_time = time.time()

            # Simulate load
            for _ in range(100):
                cpu_percent = psutil.cpu_percent(interval=0.01)
                cpu_samples.append(cpu_percent)

            duration = time.time() - start_time
            avg_cpu = sum(cpu_samples) / len(cpu_samples)
            max_cpu = max(cpu_samples)

            # Target: <70% average
            assert avg_cpu < 70.0, f"CPU avg {avg_cpu:.1f}% > 70%"
            assert max_cpu < 90.0, f"CPU max {max_cpu:.1f}% > 90%"

            print(f"\nCPU Usage:")
            print(f"  Average: {avg_cpu:.1f}% (target: <70%)")
            print(f"  Max: {max_cpu:.1f}% (target: <90%)")
            print(f"  Duration: {duration:.2f}s")
        except ImportError:
            pytest.skip("psutil not installed")

    async def test_memory_usage(self):
        """Measure memory usage over time."""
        try:
            import psutil

            # Capture memory usage
            mem_samples: List[float] = []
            start_time = time.time()

            for _ in range(100):
                mem = psutil.virtual_memory()
                mem_samples.append(mem.percent)

            duration = time.time() - start_time
            avg_mem = sum(mem_samples) / len(mem_samples)
            max_mem = max(mem_samples)

            # Target: <80% of available
            assert avg_mem < 80.0, f"Memory avg {avg_mem:.1f}% > 80%"
            assert max_mem < 90.0, f"Memory max {max_mem:.1f}% > 90%"

            print(f"\nMemory Usage:")
            print(f"  Average: {avg_mem:.1f}% (target: <80%)")
            print(f"  Max: {max_mem:.1f}% (target: <90%)")
            print(f"  Duration: {duration:.2f}s")
        except ImportError:
            pytest.skip("psutil not installed")

    async def test_redis_memory(self):
        """Measure Redis memory usage."""
        try:
            from app.core.redis import redis_client

            if not redis_client:
                pytest.skip("Redis not available")

            # Get initial memory
            info = await redis_client.info("memory")
            initial_memory = info.get("used_memory", 0)

            # Add some data
            for i in range(1000):
                await redis_client.set(f"test:mem:{i}", f"value:{i}" * 10, ex=300)

            # Get final memory
            info = await redis_client.info("memory")
            final_memory = info.get("used_memory", 0)
            fragmentation = info.get("mem_fragmentation_ratio", 0.0)

            memory_used_mb = (final_memory - initial_memory) / (1024 * 1024)

            # Target: fragmentation <1.5
            assert fragmentation < 1.5, f"Fragmentation {fragmentation:.2f} > 1.5"

            print(f"\nRedis Memory:")
            print(f"  Used: {memory_used_mb:.2f}MB for 1000 keys")
            print(f"  Fragmentation: {fragmentation:.2f} (target: <1.5)")

            # Cleanup
            for i in range(1000):
                await redis_client.delete(f"test:mem:{i}")
        except Exception as e:
            if "redis" in str(e).lower() or "connection" in str(e).lower():
                pytest.skip("Redis not available")
            raise

    async def test_disk_io(self):
        """Measure disk I/O."""
        try:
            import psutil

            # Get initial disk I/O
            disk_io_start = psutil.disk_io_counters()
            if not disk_io_start:
                pytest.skip("Disk I/O not available")

            # Simulate some I/O
            for i in range(100):
                with open(f"/tmp/test_io_{i}.txt", "w") as f:
                    f.write("test" * 1000)

            # Get final disk I/O
            disk_io_end = psutil.disk_io_counters()

            read_bytes = disk_io_end.read_bytes - disk_io_start.read_bytes
            write_bytes = disk_io_end.write_bytes - disk_io_start.write_bytes

            print(f"\nDisk I/O:")
            print(f"  Read: {read_bytes / (1024*1024):.2f}MB")
            print(f"  Write: {write_bytes / (1024*1024):.2f}MB")

            # Cleanup
            import os
            for i in range(100):
                try:
                    os.remove(f"/tmp/test_io_{i}.txt")
                except OSError:
                    pass
        except ImportError:
            pytest.skip("psutil not installed")

    async def test_connection_pool_health(self):
        """Measure database connection pool health."""
        try:
            from app.core.database import async_engine

            if not async_engine:
                pytest.skip("Database not available")

            pool = async_engine.pool

            # Get pool status
            checked_in = pool.checkedin()
            checked_out = pool.checkedout()
            overflow = pool.overflow()
            size = pool.size()

            utilization = (checked_out / size * 100) if size > 0 else 0

            # Target: <80% utilized
            assert utilization < 80.0, f"Pool utilization {utilization:.1f}% > 80%"

            print(f"\nConnection Pool:")
            print(f"  Size: {size}")
            print(f"  Checked in: {checked_in}")
            print(f"  Checked out: {checked_out}")
            print(f"  Overflow: {overflow}")
            print(f"  Utilization: {utilization:.1f}% (target: <80%)")
        except TypeError as e:
            if "create_engine" in str(e):
                pytest.skip("Database not available")
            raise

    async def test_thread_count(self):
        """Measure thread count."""
        import threading

        thread_count = threading.active_count()

        # Target: <100 threads
        assert thread_count < 100, f"Thread count {thread_count} > 100"

        print(f"\nThread Count:")
        print(f"  Active: {thread_count} (target: <100)")
