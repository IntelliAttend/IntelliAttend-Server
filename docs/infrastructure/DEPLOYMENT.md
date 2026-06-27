# IntelliAttend Deployment & Infrastructure Guide

## Architecture Overview

```
  Internet
     │
     ▼
┌──────────────────────────┐
│   Cloudflare Tunnel      │  (optional — TLS termination)
└────────┬─────────────────┘
         │
┌────────▼─────────────────┐
│   Caddy (port 80/443)    │  (optional — auto TLS via Let's Encrypt)
│   Reverse Proxy + WS     │
└────────┬─────────────────┘
         │
┌────────▼─────────────────┐
│  intelliattend-titan-api  │  port 8000
│  (FastAPI + Uvicorn)     │
│  Docker container        │
└────────┬────────┬────────┘
         │        │
         ▼        ▼
  ┌──────────┐  ┌──────────┐
  │ Redis    │  │ PostgreSQL│
  │ (cache)  │  │ (primary) │
  └──────────┘  └──────────┘
                    │
              SSH Tunnel (port 15433)
                    │
              ┌─────▼──────┐
              │ Remote DB   │
              │ 192.168.0.11│
              │ :5432       │
              └────────────┘
```

---

## Deployment Options

### 1. Self-Hosted VPS (Linux Server)

The primary production deployment. The backend runs in Docker behind Caddy.

#### Prerequisites

- Linux server with Docker and `docker compose` installed
- Public DNS A record pointing to the server IP (for TLS)
- Ports 80 and 443 open

#### Steps

```bash
# Clone the repository
git clone https://github.com/anomalyco/IntelliAttend-Server.git
cd IntelliAttend-Server

# Set up environment
cp backend/.env.example backend/.env
# Edit backend/.env with production values

# Set domain for Caddy TLS
export CADDY_DOMAIN=attendance.yourschool.ac.in

# Start everything
docker compose -f docker-compose.prod.yml up -d
```

#### Start Script (Local Dev)

```bash
./start.sh                         # uses docker-compose.yml
COMPOSE_FILE=docker-compose.prod.yml ./start.sh  # uses production compose
```

---

### 2. GCP Cloud Run

Not currently active. The CI/CD workflow exists under `.github/workflows/deploy-backend.yml`
but requires GCP secrets (`GCP_SA_EMAIL`, `GCP_WIF_PROVIDER`) to be configured.

---

## Component Reference

| Service | Container Name | Port | Purpose |
|---------|---------------|------|---------|
| **Backend** | `intelliattend-titan-api-prod` | 8000 | FastAPI + Uvicorn |
| **Redis** | `thundering-bird-prod` | 6379 | Session cache, WS backplane, DLQ |
| **Caddy** | `titan-caddy-prod` | 80/443 | HTTPS reverse proxy + auto TLS |
| **GlitchTip** | `titan-glitchtip-prod` | 9000 | Error tracking |
| **Prometheus** | `titan-prometheus-prod` | 9090 | Metrics time-series DB |
| **Grafana** | `titan-grafana-prod` | 3000 | Dashboards + visualizations |
| **Loki** | `titan-loki-prod` | 3100 | Log aggregation |
| **Jaeger** | `titan-jaeger-prod` | 16686 | Distributed tracing UI |

---

## Environment Variables

All variables live in `backend/.env`. Key values for production:

| Variable | Purpose | Production Value |
|----------|---------|-----------------|
| `ENVIRONMENT` | Runtime mode | `production` |
| `DATABASE_URL` | PostgreSQL connection | `postgresql+asyncpg://user:pass@localhost:15433/intelliattend_school` |
| `REDIS_URL` | Redis connection | `redis://:password@redis-cache:6379/0` |
| `JWT_SECRET` | Token signing | Set to a long random string |
| `QR_SECRET_KEY` | QR token signing | Set to a long random string |
| `CORS_ORIGINS` | Allowed origins | Includes the admin panel domain |
| `CADDY_DOMAIN` | TLS domain (start.sh) | `attendance.yourschool.ac.in` |
| `REDIS_PASSWORD` | Redis auth | Set securely |
| `METRICS_AUTH_TOKEN` | Prometheus scrape auth | Set securely |

---

## TLS / HTTPS

### Option A: Caddy (Recommended for self-hosted)

Caddy handles automatic TLS via Let's Encrypt. It terminates HTTPS and proxies
to the backend container.

- Config: `Caddyfile` (project root)
- Requires `CADDY_DOMAIN` env var
- Ports 80 and 443 must be publicly reachable

#### Key Features

- Auto certificate renewal
- WebSocket proxy support (required for SmartBoard WS connections)
- Security headers (X-Content-Type-Options, X-Frame-Options, etc.)
- Access logs with rotation

### Option B: Cloudflare Tunnel

Currently in use. The server connects outbound to Cloudflare's edge, so no open
ports are needed. TLS is terminated at Cloudflare.

---

## PostgreSQL

### Database

- **Engine**: PostgreSQL 15+
- **Connection**: SSH tunnel (`localhost:15433` → `192.168.0.11:5432`)
- **Driver**: `asyncpg` via SQLAlchemy async

### SSH Tunnel

Managed by `start.sh` step 1. Uses `ssh -L` with batch mode:

```bash
ssh -L 15433:localhost:5432 anji@192.168.0.11 -fN
```

Check tunnel status:
```bash
lsof -ti :15433 -sTCP:LISTEN
```

### Backup

**Script**: `backend/scripts/pg_backup.sh`

Runs via cron (daily at 02:00):
```bash
0 2 * * * /opt/intelliattend/backend/scripts/pg_backup.sh
```

- Creates timestamped `intelliattend_YYYYMMDD_HHMMSS.sql.gz` in `backend/backups/`
- 7-day retention (files older than 7 days are auto-deleted)

**Restore**:
```bash
./backend/scripts/pg_restore.sh backend/backups/intelliattend_20260626_020000.sql.gz
```

---

## Redis

Redis is used for:

1. **Session cache** — `session:{id}` HSET for active attendance sessions
2. **WebSocket backplane** — Pub/Sub cross-instance message relay
3. **Board session binding** — `board:session:{board_id}` maps board to active session
4. **WS tickets** — `ws_ticket:{ticket}` single-use 120s TTL auth tokens
5. **Dead Letter Queue** — `attendance_failed_commits` list for failed attendance writes

### Persistence

- AOF enabled (`appendonly yes`)
- Filesystem sync every second (`appendfsync everysec`)
- Max memory: 256MB with `allkeys-lru` eviction

### Failure Mode

If Redis is down:

- **WS ticket issuance** returns 503 (ticket endpoint)
- **WS backplane** falls back to local-only broadcast (same-instance clients only)
- **Session state** degrades to PostgreSQL-only queries (slower but functional)
- Cache re-populates on first access

---

## Monitoring Stack

### Metrics (`/metrics`)

The backend exposes Prometheus metrics at `GET /metrics`. Auth-protected.

#### Available Metrics

| Metric | Type | Description |
|--------|------|-------------|
| `http_requests_total` | Counter | Total HTTP requests by method/route/status |
| `http_request_duration_seconds` | Histogram | Request latency |
| `http_requests_in_progress` | Gauge | Concurrent requests |
| `ws_connections_active` | Gauge | Total active WS connections |
| `ws_rooms_active` | Gauge | Total active WS rooms |
| `ws_connects_total` | Counter | WS connections by room type |
| `ws_disconnects_total` | Counter | WS disconnections by room type |
| `ws_messages_sent_total` | Counter | WS messages by room type |
| `ws_broadcast_errors_total` | Counter | WS broadcast failures by room type |
| `system_cpu_percent` | Gauge | CPU utilization |
| `system_memory_percent` | Gauge | Memory utilization |
| `system_disk_percent` | Gauge | Disk utilization |

### Grafana

- URL: `http://<server>:3000`
- Default credentials: `admin` / (set via `GRAFANA_ADMIN_PASSWORD`)
- Pre-provisioned datasources: Prometheus, Loki

### Alert Rules

Defined in `monitoring/prometheus/alert_rules.yml`:

| Alert | Condition | Severity |
|-------|-----------|----------|
| `HighErrorRate` | 5xx rate > 5% for 2 min | Warning |
| `HighWSDisconnects` | Disconnect rate > 10/s for 2 min | Warning |
| `NoWSConnections` | Zero WS connections for 5 min | Critical |
| `HighMemoryUsage` | Memory > 85% for 5 min | Warning |
| `HighDiskUsage` | Disk > 85% for 5 min | Warning |

### Error Tracking (GlitchTip)

- URL: `http://<server>:9000`
- Catches unhandled exceptions and logs them with stack traces
- Configured via `GLITCHTIP_DSN` in `.env`

### Logging

- **App log**: `backend/logs/app.log` — TimedRotatingFileHandler (midnight, 14-day retention)
- **Watchdog log**: `backend/logs/watchdog.log` — launchd process log
- **Log maintenance**: `backend/scripts/log_maintenance.sh` — archives + compresses + auto-cleanup

---

## WebSocket Architecture

### Connection Flow

1. SmartBoard requests a WS ticket: `POST /api/v1/websocket/ticket`
   - Returns `{ticket, url, expires_in: 120}`
   - Ticket stored in Redis (`ws_ticket:{ticket}`)
2. Board connects via WebSocket: `ws://host/ws?ticket=<ticket>`
3. Server validates ticket, auto-joins active session room
4. Redis Pub/Sub backplane relays messages across instances

### Room Types

| Room Pattern | Purpose |
|-------------|---------|
| `section:{code}` | Student lifecycle events |
| `attendance:{session_id}` | Faculty + SmartBoard live attendance |
| `board:{board_id}` | Private board notifications |
| `faculty:{faculty_id}` | Private faculty notifications |
| `user:{student_id}` | Private student notifications |

### Recovery

On server restart:
1. SmartBoard reconnects with exponential backoff
2. `GET /api/v1/session/current-state` returns canonical session state
3. Board auto-joins active session from Redis `board:session:{board_id}`
4. Faculty clients re-connect and re-subscribe

### Health Endpoint

```
GET /api/v1/ws/status
```

Returns:
```json
{
  "sockets_connected": 12,
  "rooms_active": 8,
  "breakdown": {"boards": 1, "attendance": 2, "sections": 0, "faculty": 3, "users": 0}
}
```

---

## Recovery Quick Reference

| Scenario | Action |
|----------|--------|
| **Database corruption** | `./scripts/pg_restore.sh backups/<latest>` |
| **Redis data loss** | Restart Redis — cache self-repopulates |
| **Server restart** | Boards reconnect, session state from `/session/current-state` |
| **Full server failure** | Provision new server → deploy → restore DB → update DNS |

Full details: [`docs/RECOVERY_RUNBOOK.md`](../RECOVERY_RUNBOOK.md)

---

## Security

- **TLS**: Caddy auto TLS or Cloudflare tunnel
- **Auth**: Firebase Auth (tokens validated by `firebase.py`)
- **WS auth**: Single-use ticket (120s TTL) avoids tokens in query strings
- **Metrics auth**: Bearer token or IP whitelist
- **Rate limiting**: slowapi — 5 req/min on OTP endpoints
- **CORS**: Restricted to configured origins
- **Security headers**: X-Content-Type-Options, X-Frame-Options, X-XSS-Protection, Referrer-Policy

---

## File Reference

| Path | Purpose |
|------|---------|
| `docker-compose.yml` | Development compose file |
| `docker-compose.prod.yml` | Production compose (all services) |
| `Caddyfile` | Caddy reverse proxy config |
| `start.sh` | Startup script (tunnel + Docker + health check) |
| `backend/.env` | Environment variables |
| `backend/scripts/pg_backup.sh` | PostgreSQL backup |
| `backend/scripts/pg_restore.sh` | PostgreSQL restore |
| `backend/scripts/log_maintenance.sh` | Log archive + cleanup |
| `monitoring/prometheus/prometheus.yml` | Prometheus scrape config |
| `monitoring/prometheus/alert_rules.yml` | Alert rules |
| `grafana/datasources/datasources.yml` | Grafana datasource provisioning |
| `backend/main.py` | FastAPI entry point |
| `backend/app/core/config.py` | Settings from env vars |
| `backend/app/core/observability/` | Metrics, tracing, logging setup |
| `backend/app/services/system/websocket_manager.py` | WS connection manager |
