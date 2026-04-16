"""
Measure the end-to-end performance of FacultyService.get_sync_data()
after Phase 1.2 + 2.1 optimizations.
"""

import asyncio
import os
import sys
import time

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.redis import close_redis, init_redis
from app.services.faculty_service import FacultyService


async def main():
    await init_redis()
    faculty_id = os.getenv("FACULTY_ID", "FAC03")
    iterations = 5
    durations = []

    print(f"🚀 Measuring get_sync_data() for faculty: {faculty_id}")
    print(f"   ({iterations} iterations, skipping cold start)\n")

    for i in range(iterations):
        start = time.perf_counter()
        result = await FacultyService.get_sync_data(faculty_id)
        elapsed_ms = (time.perf_counter() - start) * 1000

        if "error" in result:
            print(f"  ❌ Iteration {i+1}: Error — {result['error']}")
            continue

        # Count data returned
        schedule = result.get("weekly_schedule", [])
        total_classes = sum(len(d.get("classes", [])) for d in schedule)
        cohorts = result.get("cohorts", [])
        adhoc = result.get("adhoc_sessions", [])

        tag = "(cold start)" if i == 0 else ""
        print(
            f"  ⏱️  Iteration {i+1}: {elapsed_ms:>8.2f}ms  "
            f"[{total_classes} classes, {len(cohorts)} cohorts, {len(adhoc)} adhoc] {tag}"
        )
        durations.append(elapsed_ms)
        await asyncio.sleep(0.5)

    if not durations:
        print("\n❌ No successful iterations. Check faculty ID.")
        return

    # Skip cold start for "warm" stats
    warm = durations[1:] if len(durations) > 1 else durations

    print(f"\n{'='*55}")
    print("📊 RESULTS (End-to-End get_sync_data)")
    print(f"{'='*55}")
    print(f"  Cold Start:    {durations[0]:>8.2f}ms")
    print(f"  Warm Average:  {sum(warm)/len(warm):>8.2f}ms")
    print(f"  Warm Min:      {min(warm):>8.2f}ms")
    print(f"  Warm Max:      {max(warm):>8.2f}ms")
    print(f"{'='*55}")

    await close_redis()


if __name__ == "__main__":
    asyncio.run(main())
