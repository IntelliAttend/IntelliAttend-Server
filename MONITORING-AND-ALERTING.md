# Monitoring and Alerting

**Date:** July 22, 2026
**Auditor:** Engineering Validation Program (EVP) — Stage 4
**Purpose:** What to monitor, when to alert, who to respond.

---

## Current Monitoring Stack

| Component | Tool | Status |
|---|---|---|
| Backend Metrics | Prometheus (Docker) | ✅ Running |
| Dashboards | Grafana (Docker) | ✅ Running |
| Error Tracking | Sentry | ✅ Configured |
| Log Aggregation | Docker json-file driver | ⚠️ Basic |
| Health Checks | /health, /health/live, /health/ready | ✅ Implemented |
| WebSocket Status | /ws/status | ✅ Implemented |

---

## Health Endpoints

### `/health` — Full Health Check
```json
{
  "status": "ok",
  "service": "IntelliAttend Backend",
  "version": "4.1.0",
  "env": "production",
  "uptime_seconds": 5578,
  "system": {
    "cpu_percent": 6.6,
    "memory": {"percent": 59.4, "process_mb": 130.8},
    "disk_percent": 49.2,
    "threads": 7
  }
}
```

### `/health/live` — Liveness Probe
```json
{"status": "alive", "timestamp": "2026-07-22T16:09:21Z"}
```

### `/health/ready` — Readiness Probe
```json
{
  "status": "ready",
  "dependencies": {"postgres": "ready", "redis": "ready"}
}
```

### `/ws/status` — WebSocket Status
```json
{
  "status": "ok",
  "instance_id": "02c4dc54",
  "sockets_connected": 1,
  "rooms_active": 0,
  "breakdown": {"boards": 0, "attendance": 0, "sections": 0, "faculty": 0, "users": 0}
}
```

---

## Monitoring Rules

### Critical Alerts (Page Immediately)

| Rule | Condition | Action |
|---|---|---|
| **Backend Down** | `/health/live` fails for 2 min | Restart container; page on-call |
| **PostgreSQL Down** | `/health/ready` postgres="down" for 1 min | Restart PostgreSQL; page on-call |
| **Redis Down** | `/health/ready` redis="down" for 1 min | Restart Redis; page on-call |
| **High Error Rate** | Sentry error count > 10/min for 5 min | Investigate; page if critical |

### Warning Alerts (Notify Team)

| Rule | Condition | Action |
|---|---|---|
| **High Memory** | Backend process memory > 500 MB | Investigate; consider restart |
| **High CPU** | Backend CPU > 80% for 5 min | Investigate; check for runaway tasks |
| **Redis Fragmentation** | mem_fragmentation_ratio > 3.0 | Restart Redis; enable activedefrag |
| **Redis Memory High** | used_memory > 200 MB (80% of max) | Investigate key growth |
| **WebSocket Storm** | sockets_connected > 1000 | Monitor; may need rate limiting |
| **Session Stuck** | Active session > 3 hours | Auto-expiry should catch; verify |
| **Period Alert Accumulation** | period_alert:* keys > 1000 | Investigate TTL; memory leak |

### Info Alerts (Log Only)

| Rule | Condition | Action |
|---|---|---|
| **Backend Restart** | Container restart count increases | Log; verify health after |
| **Session Created** | New session created | Log for audit |
| **Session Ended** | Session closed | Log for audit |
| **Board Disconnect** | Board WS disconnects | Log; auto-recovery expected |

---

## Key Metrics to Track

### Backend Metrics

| Metric | Source | Alert Threshold |
|---|---|---|
| Request latency (p50, p95, p99) | Prometheus | p99 > 2s |
| Error rate (4xx, 5xx) | Prometheus | > 5% for 5 min |
| Active WebSocket connections | /ws/status | > 1000 |
| Background task failures | Logs | Any failure |
| Worker memory usage | Docker stats | > 500 MB |

### Redis Metrics

| Metric | Source | Alert Threshold |
|---|---|---|
| Memory usage | `redis-cli info memory` | > 200 MB |
| Fragmentation ratio | `redis-cli info memory` | > 3.0 |
| Connected clients | `redis-cli info clients` | > 100 |
| Evicted keys | `redis-cli info stats` | > 0 |
| Key count | `redis-cli dbsize` | > 10000 |

### PostgreSQL Metrics

| Metric | Source | Alert Threshold |
|---|---|---|
| Connection count | `pg_stat_activity` | > 80% of max |
| Query latency | `pg_stat_statements` | p99 > 1s |
| Deadlocks | `pg_stat_database` | > 0 |
| Table bloat | `pg_stat_user_tables` | > 50% bloat |
| WAL size | `pg_stat_bgwriter` | > 1 GB |

### SmartBoard Metrics

| Metric | Source | Alert Threshold |
|---|---|---|
| Board online count | /ws/status breakdown.boards | < expected boards |
| Board heartbeat age | Redis presence:board:* TTL | < 60s remaining |
| Board update version | Board profile app_version | Below minimum |

---

## Grafana Dashboards

### Recommended Dashboards

1. **System Overview**
   - Backend CPU, Memory, Threads
   - Request rate, Error rate, Latency
   - Active WebSocket connections

2. **Redis Dashboard**
   - Memory usage, Fragmentation
   - Key count, Evictions
   - Operation latency

3. **PostgreSQL Dashboard**
   - Connection count, Query latency
   - Table sizes, Index usage
   - Deadlocks, WAL size

4. **Session Dashboard**
   - Active sessions count
   - Session creation rate
   - Attendance submission rate
   - Session duration distribution

5. **SmartBoard Dashboard**
   - Board online/offline status
   - Board heartbeat freshness
   - Board attendance queue length

---

## Log Analysis

### Key Log Patterns

```bash
# Errors
docker logs intelliattend-backend 2>&1 | grep -i "error\|exception\|fail"

# Session lifecycle
docker logs intelliattend-backend 2>&1 | grep -i "session.*created\|session.*ended\|session.*expired"

# Attendance
docker logs intelliattend-backend 2>&1 | grep -i "attendance.*marked\|attendance.*submitted"

# WebSocket
docker logs intelliattend-backend 2>&1 | grep -i "ws.*connect\|ws.*disconnect"

# Redis
docker logs intelliattend-backend 2>&1 | grep -i "redis.*fail\|redis.*unavailable"
```

### Log Rotation

```yaml
# docker-compose.prod.yml
logging:
  driver: json-file
  options:
    max-size: "10m"
    max-file: "3"
```

**Current:** 10MB per file, 3 files max = 30MB max log storage

---

## Alerting Channels

| Severity | Channel | Response Time |
|---|---|---|
| Critical | Phone call + SMS | Immediate |
| Warning | Slack/Email | Within 1 hour |
| Info | Log only | Next business day |

---

## Monitoring Checklist

- [ ] Prometheus scraping backend metrics
- [ ] Grafana dashboards configured
- [ ] Sentry error tracking active
- [ ] Health check endpoints responding
- [ ] Log rotation configured
- [ ] Alert rules defined
- [ ] Alert channels configured
- [ ] On-call schedule defined
- [ ] Runbook accessible to on-call
