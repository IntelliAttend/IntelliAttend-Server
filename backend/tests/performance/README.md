# Performance Testing Framework

> Gate F: Performance & Reliability Certification
> Measure first, redesign only if measurements justify it.

---

## Overview

This directory contains performance tests for IntelliAttend.

**Mindset:** From "Is the software correct?" to "Will the system survive reality?"

---

## Test Structure

```
performance/
├── conftest.py              # Shared fixtures and utilities
├── test_api_latency.py      # F1: API Certification
├── test_runtime_metrics.py  # F2: Runtime Certification
├── test_classroom_sim.py    # F3: Classroom Certification
├── test_resource_usage.py   # F4: Resource Certification
├── test_scalability.py      # F5: Scalability Certification
├── test_recovery.py         # F6: Recovery Certification
├── test_memory.py           # F7: Memory Certification
├── test_soak.py             # F8: Soak Testing
└── reports/                 # Generated reports
    └── PRODUCTION_CERTIFICATION_REPORT.md
```

---

## Running Tests

```bash
# Run all performance tests
pytest tests/performance/ -v

# Run specific certification
pytest tests/performance/test_api_latency.py -v

# Run with live infrastructure
pytest tests/performance/ -v --run-integration

# Run soak test (8 hours)
pytest tests/performance/test_soak.py -v --duration=28800

# Run classroom simulation
pytest tests/performance/test_classroom_sim.py -v --classrooms=10
```

---

## Performance Targets

### F1: API Certification

| Endpoint          | p50   | p95   | p99   |
| ----------------- | ----- | ----- | ----- |
| Create Session    | <500ms| <800ms| <1s   |
| Verify OTP        | <150ms| <250ms| <300ms|
| Submit Attendance | <250ms| <400ms| <500ms|
| End Session       | <500ms| <800ms| <1s   |
| Board Sync        | <250ms| <400ms| <500ms|

### F2: Runtime Certification

**Redis:**
- GET: <1ms
- SET: <1ms
- Pipeline: <5ms for 100 ops

**PostgreSQL:**
- Simple query: <10ms
- Complex query: <50ms
- Connection pool: <80% utilized

**WebSocket:**
- Broadcast: <100ms
- Reconnect: <2s

### F3: Classroom Certification

- 10 classrooms simultaneously
- All faculty arrive within 30s
- All sessions start within 60s
- Attendance marked within 5s per student
- All sessions end within 30s

### F4: Resource Certification

- CPU: <70% average
- Memory: <80% of available
- Disk: <70% utilized
- No memory leaks over 8 hours

### F5: Scalability Certification

- Linear latency increase up to 20 classrooms
- Graceful degradation at 50 classrooms
- No crashes under load

### F6: Recovery Certification

- Redis restart: <5s recovery
- Backend restart: <10s recovery
- Board reconnect: <3s
- Data loss: 0

### F7: Memory Certification

- 8-hour run
- Memory growth: <10%
- No thread leaks
- No connection leaks

### F8: Soak Testing

- 24-48 hour continuous run
- Memory stability
- Queue stability
- No performance degradation

---

## Report Format

All tests generate evidence for `PRODUCTION_CERTIFICATION_REPORT.md`.

Example:

```markdown
## API Certification

| Endpoint          | p50   | p95   | p99   | Target | Status |
| ----------------- | ----- | ----- | ----- | ------ | ------ |
| Create Session    | 420ms | 680ms | 890ms | <1s    | ✅     |
| Verify OTP        | 120ms | 190ms | 250ms | <300ms | ✅     |
| Submit Attendance | 180ms | 320ms | 450ms | <500ms | ✅     |
| End Session       | 380ms | 620ms | 850ms | <1s    | ✅     |
| Board Sync        | 150ms | 280ms | 420ms | <500ms | ✅     |

**Overall:** PASS
```

---

## Integration with CI/CD

Performance tests can be run:
1. Manually before releases
2. As part of Gate F certification
3. In staging environment with production-like data
4. As part of continuous performance monitoring

---

## Notes

- All tests require live infrastructure (Redis, PostgreSQL)
- Use `--run-integration` flag to run integration tests
- Soak tests should be run in isolated environment
- Reports are generated in `tests/performance/reports/`
