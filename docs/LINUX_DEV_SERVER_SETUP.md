# Linux Production Server Setup Guide

This document describes the **current** IntelliAttend production server setup running on the Linux PC.

---

## Architecture Overview

```
Cloudflare Edge
    │
    ├── intelliattend.balaseetharamanjaneyulu.com  (Production)
    │   └── Cloudflare Tunnel ───► localhost:8000
    │
    └── api-dev.balaseetharamanjaneyulu.com         (Development — Mac tunnel)
        └── Cloudflare Tunnel ───► localhost:8000 (Mac)

Linux Host (Docker Compose)
    ├── spatial-auth-backend-prod  (FastAPI on :8000)
    ├── redis-cache-prod          (Redis on :6379)
    ├── glitchtip-prod            (Error tracking on :9000)
    │   ├── glitchtip-postgres
    │   └── glitchtip-redis
    ├── loki-prod                 (Log aggregation on :3100)
    ├── promtail-prod             (Log collector)
    └── grafana-prod              (Dashboards on :3000)
```

---

## Prerequisites

- Ubuntu Linux PC (22.04 LTS or 24.04 LTS)
- Docker & Docker Compose installed
- Git
- `cloudflared` installed and authenticated
- Secrets: `.env` file + Firebase service account JSON

---

## 1. Clone the Repository

```bash
git clone https://github.com/IntelliAttend/IntelliAttend-Server.git
cd IntelliAttend-Server
```

---

## 2. Transfer Secrets

Copy these files from the Mac into `IntelliAttend-Server/backend/`:

| File | Purpose |
|------|---------|
| `backend/.env` | Environment variables (CORS, JWT, Firebase config) |
| `backend/firebase-credentials.json` | Firebase service account key |
| `config/serviceAccountKey.json` | Legacy Firebase credentials (some scripts) |

---

## 3. Start the Stack

```bash
docker compose -f docker-compose.prod.yml up -d
```

This starts all services defined in `docker-compose.prod.yml`:
- **redis-cache-prod** — Redis with append-only persistence (256 MB max)
- **spatial-auth-backend-prod** — FastAPI backend (Uvicorn, port 8000)
- **glitchtip-prod** — Self-hosted Sentry-compatible error tracking (port 9000)
- **loki-prod** — Log aggregation (port 3100)
- **promtail-prod** — Container log scraper
- **grafana-prod** — Metrics & log dashboards (port 3000)

### Rebuild a single service after code changes

```bash
docker compose -f docker-compose.prod.yml up -d --build spatial-auth-backend
```

### View logs

```bash
docker compose -f docker-compose.prod.yml logs -f spatial-auth-backend
```

---

## 4. Cloudflare Tunnel

The server is exposed via the **intelliattend** Cloudflare tunnel, which routes:

| Domain | Tunnel | Service |
|--------|--------|---------|
| `intelliattend.balaseetharamanjaneyulu.com` | `intelliattend` | `http://localhost:8000` |
| `api-dev.balaseetharamanjaneyulu.com` | `intelliattend` | `http://localhost:8000` |

### Config file (`~/.cloudflared/config.yml`):

```yaml
tunnel: intelliattend
credentials-file: /home/<user>/.cloudflared/<uuid>.json

ingress:
  - hostname: intelliattend.balaseetharamanjaneyulu.com
    service: http://localhost:8000
  - hostname: api-dev.balaseetharamanjaneyulu.com
    service: http://localhost:8000
  - service: http_status:404
```

### Tunnel commands

```bash
# Restart
cloudflared tunnel restart intelliattend

# Check status
cloudflared tunnel info intelliattend

# Verify endpoint
curl -I https://intelliattend.balaseetharamanjaneyulu.com/api/v1/health
```

---

## 5. Environment Configuration

The backend reads configuration from `backend/.env`. Key variables:

| Variable | Value (Production) |
|----------|-------------------|
| `ENVIRONMENT` | `production` |
| `DEBUG` | `False` |
| `REDIS_URL` | `redis://redis-cache:6379/0` |
| `GLITCHTIP_DSN` | `http://glitchtip-prod:8000/1` |
| `CORS_ORIGINS` | Includes `https://intelliattend.balaseetharamanjaneyulu.com` |

Note: Docker Compose overrides `ENVIRONMENT` and `REDIS_URL` via `environment` block in docker-compose.prod.yml. The `.env` file provides the rest.

---

## 6. Monitoring Stack

### Grafana
- URL: `http://<linux-ip>:3000`
- Default login: `admin` / `admin`
- Pre-configured dashboards:
  - Server health (system CPU, memory, active connections, request latency)
- Datasources: Loki (logs), Prometheus (metrics)
- Alert rules configured for high latency, error rate, low disk

### Loki + Promtail
- Scrapes Docker container logs automatically
- Each log line tagged with container name, service name

### GlitchTip (Error Tracking)
- URL: `http://<linux-ip>:9000`
- Captures all unhandled exceptions with trace context
- Backend sends errors via `GLITCHTIP_DSN` environment variable

### Prometheus
- Scrapes `/metrics` endpoint on the backend every 15s
- Collects: request count, latency histograms, active websockets, system CPU/RAM

---

## 7. Common Operations

```bash
# Full stack restart
docker compose -f docker-compose.prod.yml down
docker compose -f docker-compose.prod.yml up -d

# Check container health
docker ps --filter "name=prod"

# View all logs
docker compose -f docker-compose.prod.yml logs -f

# Update code and rebuild
git pull
docker compose -f docker-compose.prod.yml up -d --build spatial-auth-backend

# Access backend shell
docker exec -it spatial-auth-backend-prod /bin/bash
```

---

## 8. URLs Summary

| Service | URL | Internal Port |
|---------|-----|---------------|
| API (Production) | `https://intelliattend.balaseetharamanjaneyulu.com` | 8000 |
| API (Dev) | `https://api-dev.balaseetharamanjaneyulu.com` | 8000 |
| Grafana | `http://<linux-ip>:3000` | 3000 |
| GlitchTip | `http://<linux-ip>:9000` | 9000 |
| Redis | `redis://redis-cache:6379` | 6379 |
| Loki | `http://<linux-ip>:3100` | 3100 |
| OpenAPI Docs | `https://intelliattend.balaseetharamanjaneyulu.com/docs` | 8000 |
