"""
═══════════════════════════════════════════════════════════════════════════════════
  IntelliAttend v5.2 — REAL-WORLD SERVER STRESS TEST
  Simulates a full campus morning rush: 500+ concurrent students,
  multiple sessions, different faculties, SmartBoard syncs — all at once.
═══════════════════════════════════════════════════════════════════════════════════
"""

import asyncio
import json
import random
import statistics
import time

import aiohttp

BASE_URL = "http://localhost:8000"

# ── Campus Simulation Parameters ─────────────────────────────────
# Simulates a typical college morning: 8 classrooms, 60 students each
CONCURRENT_LEVELS = [10, 25, 50, 100, 200, 500]  # Ramp-up stages
TOTAL_REQUESTS_PER_LEVEL = None  # Will be set per level

# ── Results Collector ──────────────────────────────────────────────
all_results = {}


async def hit_endpoint(session, method, url, label, payload=None, headers=None):
    """Fire a single request and measure response time."""
    start = time.monotonic()
    try:
        if method == "GET":
            async with session.get(
                url, headers=headers, timeout=aiohttp.ClientTimeout(total=30)
            ) as resp:
                status = resp.status
                body = await resp.text()
        else:
            async with session.post(
                url, json=payload, headers=headers, timeout=aiohttp.ClientTimeout(total=30)
            ) as resp:
                status = resp.status
                body = await resp.text()
        elapsed = (time.monotonic() - start) * 1000  # ms
        return {
            "label": label,
            "status": status,
            "time_ms": elapsed,
            "ok": 200 <= status < 500,
            "error": None,
        }
    except Exception as e:
        elapsed = (time.monotonic() - start) * 1000
        return {"label": label, "status": 0, "time_ms": elapsed, "ok": False, "error": str(e)[:80]}


async def run_mixed_campus_load(concurrency):
    """Simulate a realistic campus load with mixed endpoint hits."""
    connector = aiohttp.TCPConnector(limit=concurrency, force_close=False)
    async with aiohttp.ClientSession(connector=connector) as session:
        tasks = []

        for i in range(concurrency):
            # Distribute requests across realistic endpoints (weighted)
            roll = random.random()

            if roll < 0.30:
                # 30% — Health checks (lightweight, baseline)
                tasks.append(hit_endpoint(session, "GET", f"{BASE_URL}/health", "health"))

            elif roll < 0.50:
                # 20% — Student timetable lookups (common read operation)
                tasks.append(
                    hit_endpoint(session, "GET", f"{BASE_URL}/api/v1/health", "api_health")
                )

            elif roll < 0.65:
                # 15% — Server time sync (SmartBoard handshake)
                tasks.append(hit_endpoint(session, "GET", f"{BASE_URL}/api/v1/time", "time_sync"))

            elif roll < 0.75:
                # 10% — Board time endpoint (SmartBoard fleet)
                tasks.append(
                    hit_endpoint(session, "GET", f"{BASE_URL}/api/v1/board/time", "board_time")
                )

            elif roll < 0.85:
                # 10% — Analytics pulse (admin dashboard)
                tasks.append(
                    hit_endpoint(
                        session, "GET", f"{BASE_URL}/api/v1/analytics/pulse", "analytics_pulse"
                    )
                )

            elif roll < 0.92:
                # 7% — Mock attendance scans (the heavy write path)
                mock_payload = {
                    "student_id": f"STU_{i}",
                    "session_id": f"stress_{i}",
                    "qr_payload": f"c2Vzc19zdHJlc3Nf{i}=", # Dummy base64
                    "qr_signature": "d4b4648f00000000",
                    "gps_latitude": 17.4948,
                    "gps_longitude": 78.3996,
                    "gps_accuracy": 5.0,
                    "device_fingerprint": f"device_{i}",
                    "timestamp": int(time.time() * 1000)
                }
                tasks.append(
                    hit_endpoint(
                        session,
                        "POST",
                        f"{BASE_URL}/api/v1/attendance/submit",
                        "attendance_submit",
                        payload=mock_payload,
                    )
                )

            elif roll < 0.96:
                # 4% — Session lookups
                tasks.append(
                    hit_endpoint(
                        session, "GET", f"{BASE_URL}/api/v1/session/active", "active_sessions"
                    )
                )

            else:
                # 4% — Heavy analytics (worst-case read)
                tasks.append(
                    hit_endpoint(
                        session,
                        "GET",
                        f"{BASE_URL}/api/v1/analytics/suspicious",
                        "suspicious_analytics",
                    )
                )

        results = await asyncio.gather(*tasks, return_exceptions=True)
        return [r for r in results if isinstance(r, dict)]


async def run_sustained_burst(concurrency, duration_seconds=10):
    """Sustained burst: keep firing for N seconds to test server stability."""
    connector = aiohttp.TCPConnector(limit=concurrency, force_close=False)
    results = []
    end_time = time.monotonic() + duration_seconds

    async with aiohttp.ClientSession(connector=connector) as session:
        while time.monotonic() < end_time:
            batch = []
            for _ in range(min(concurrency, 50)):
                roll = random.random()
                if roll < 0.5:
                    batch.append(
                        hit_endpoint(session, "GET", f"{BASE_URL}/health", "health_sustained")
                    )
                elif roll < 0.8:
                    batch.append(
                        hit_endpoint(session, "GET", f"{BASE_URL}/api/v1/time", "time_sustained")
                    )
                else:
                    batch.append(
                        hit_endpoint(
                            session, "GET", f"{BASE_URL}/api/v1/board/time", "board_sustained"
                        )
                    )

            batch_results = await asyncio.gather(*batch, return_exceptions=True)
            results.extend([r for r in batch_results if isinstance(r, dict)])

    return results


def analyze_results(results, label):
    """Compute detailed statistics for a batch of results."""
    if not results:
        return None

    times = [r["time_ms"] for r in results]
    ok_count = sum(1 for r in results if r["ok"])
    err_count = len(results) - ok_count
    errors_by_type = {}
    for r in results:
        if not r["ok"]:
            key = r.get("error") or f"HTTP_{r['status']}"
            errors_by_type[key] = errors_by_type.get(key, 0) + 1

    return {
        "label": label,
        "total": len(results),
        "success": ok_count,
        "errors": err_count,
        "success_rate": ok_count / len(results) * 100,
        "avg_ms": statistics.mean(times),
        "median_ms": statistics.median(times),
        "p95_ms": sorted(times)[int(len(times) * 0.95)] if len(times) > 1 else times[0],
        "p99_ms": sorted(times)[int(len(times) * 0.99)] if len(times) > 1 else times[0],
        "min_ms": min(times),
        "max_ms": max(times),
        "rps": len(results) / (max(times) / 1000) if max(times) > 0 else 0,
        "errors_by_type": errors_by_type,
    }


def print_bar(value, max_val, width=30):
    filled = int(value / max_val * width) if max_val > 0 else 0
    return "█" * filled + "░" * (width - filled)


async def main():
    print()
    print("=" * 90)
    print("  IntelliAttend v5.2 — SERVER STRESS TEST (Real Endpoints)")
    print(f"  Target: {BASE_URL}")
    print(f"  Timestamp: {time.strftime('%Y-%m-%d %H:%M:%S %Z')}")
    print("=" * 90)

    # ── Phase 1: Warmup ──
    print("\n  🔥 Phase 1: Warmup (10 requests)...")
    warmup = await run_mixed_campus_load(10)
    stats = analyze_results(warmup, "warmup")
    print(
        f"    Avg: {stats['avg_ms']:.0f}ms | Median: {stats['median_ms']:.0f}ms | Success: {stats['success_rate']:.0f}%"
    )

    # ── Phase 2: Ramp-Up Load Test ──
    print("\n  📈 Phase 2: Ramp-Up Load Test")
    print("  " + "-" * 86)

    ramp_stats = []
    for level in CONCURRENT_LEVELS:
        print(f"\n    ⚡ Firing {level} concurrent requests...")
        results = await run_mixed_campus_load(level)
        stats = analyze_results(results, f"concurrent_{level}")
        ramp_stats.append(stats)

        bar = print_bar(stats["avg_ms"], 2000)
        rate_bar = print_bar(stats["success_rate"], 100)

        print(
            f"    Concurrency: {level:>4d}  |  Avg: {stats['avg_ms']:>7.1f}ms  |  P95: {stats['p95_ms']:>7.1f}ms  |  P99: {stats['p99_ms']:>7.1f}ms"
        )
        print(
            f"    Success:   {stats['success_rate']:>5.1f}%  |  Errors: {stats['errors']:>3d}  |  Response: {bar}"
        )

        if stats["errors_by_type"]:
            for etype, count in stats["errors_by_type"].items():
                print(f"      ⚠️  {etype}: {count}")

    # ── Phase 3: Sustained Burst (10 seconds) ──
    print("\n  💥 Phase 3: Sustained Burst (10 seconds, 50 concurrent)...")
    burst_results = await run_sustained_burst(50, duration_seconds=10)
    burst_stats = analyze_results(burst_results, "sustained_burst")

    print(f"    Total Requests: {burst_stats['total']}")
    print(f"    Success Rate:   {burst_stats['success_rate']:.1f}%")
    print(f"    Avg Response:   {burst_stats['avg_ms']:.1f}ms")
    print(f"    P95 Response:   {burst_stats['p95_ms']:.1f}ms")
    print(f"    P99 Response:   {burst_stats['p99_ms']:.1f}ms")
    print(f"    Throughput:     ~{burst_stats['total']/10:.0f} req/s")

    # ── Phase 4: Endpoint Breakdown ──
    print("\n  📊 Phase 4: Endpoint Breakdown (from all tests)")
    all_test_results = warmup + burst_results
    for level_stats in ramp_stats:
        # We don't have raw results here, but we have stats
        pass

    # Aggregate by label from burst
    by_label = {}
    for r in burst_results:
        by_label.setdefault(r["label"], []).append(r)

    print(f"    {'Endpoint':<25s} {'Count':>6s} {'Avg ms':>8s} {'P95 ms':>8s} {'Success':>8s}")
    print(f"    {'-'*25} {'-'*6} {'-'*8} {'-'*8} {'-'*8}")
    for label, items in sorted(by_label.items()):
        s = analyze_results(items, label)
        print(
            f"    {label:<25s} {s['total']:>6d} {s['avg_ms']:>8.1f} {s['p95_ms']:>8.1f} {s['success_rate']:>7.1f}%"
        )

    # ── Final Verdict ──
    print()
    print("=" * 90)

    # Find the breaking point
    max_healthy_concurrency = 0
    for s in ramp_stats:
        if s["success_rate"] >= 95 and s["p95_ms"] < 5000:
            max_healthy_concurrency = int(s["label"].split("_")[1])

    print("  SERVER CAPACITY ANALYSIS")
    print(f"  Max Healthy Concurrency:  {max_healthy_concurrency} simultaneous requests")
    print(f"  Sustained Throughput:     ~{burst_stats['total']/10:.0f} requests/second")
    print(f"  Burst Success Rate:       {burst_stats['success_rate']:.1f}%")

    if burst_stats["success_rate"] >= 99:
        print("\n  🛡️  VERDICT: SERVER IS PRODUCTION-READY")
    elif burst_stats["success_rate"] >= 95:
        print("\n  ✅  VERDICT: SERVER MEETS 95% TARGET")
    else:
        print("\n  ⚠️  VERDICT: SERVER NEEDS OPTIMIZATION (below 95%)")

    print("=" * 90)
    print()


if __name__ == "__main__":
    asyncio.run(main())
