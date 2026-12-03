# IntelliAttend Production Inventory

**Date**: 2026-07-17  
**Server**: DigitalOcean Droplet `68.183.83.100`  
**Status**: Verified via SSH

---

## 1. System

| Property | Value |
|----------|-------|
| OS | Ubuntu 24.04 LTS |
| Kernel | 6.8.0-124-generic |
| Architecture | x86_64 |
| CPUs | 2 vCPUs |
| RAM | 1.9 GB |
| Disk | 58 GB (10% used) |
| Uptime | 22 hours |

---

## 2. Docker

| Property | Value |
|----------|-------|
| Docker | 29.1.3 |
| Docker Compose | 2.40.3 |
| Running Containers | 1 (`intelliattend-backend`) |
| Stopped Containers | 1 (`ecstatic_burnell` - old/unknown) |
| Docker Volumes | **NONE** |
| Docker Networks | **NONE** (only default bridge/host/none) |

---

## 3. Backend Container

| Property | Value |
|----------|-------|
| Container Name | `intelliattend-backend` |
| Image | `intelliattend-backend:latest` |
| Status | **healthy** (Up 22 hours) |
| Command | `uvicorn main:app --host 0.0.0.0 --port 8000` |
| Port | 8000:8000 |
| Restart Policy | `unless-stopped` |
| Created | 2026-07-16T16:49:29Z |

### Mounts
| Host Path | Container Path | Mode |
|-----------|----------------|------|
| `/opt/intelliattend/backend/serviceAccountKey.json` | `/app/serviceAccountKey.json` | read-only |

### Environment Variables
| Variable | Value |
|----------|-------|
| `ENVIRONMENT` | `production` ✓ |
| `DEBUG` | `False` ✓ |
| `HOST` | `0.0.0.0` |
| `PORT` | `8000` |
| `JWT_SECRET` | Configured ✓ |
| `JWT_ALGORITHM` | `HS256` |
| `JWT_EXPIRES_IN` | `86400` |
| `FIREBASE_PROJECT_ID` | `intelliattend-3745-prod` |
| `GOOGLE_APPLICATION_CREDENTIALS` | `/app/serviceAccountKey.json` |
| `CORS_ORIGINS` | Configured ✓ |
| `LOG_LEVEL` | `INFO` |
| `SENTRY_DSN` | Configured ✓ |
| `DATABASE_URL` | **NOT SET** |
| `REDIS_URL` | **NOT SET** |

---

## 4. Data Storage

### Data storage (current)

The backend uses **PostgreSQL and Redis**, not Firestore. This section was
historically incorrect and has been corrected.

| Property | Value |
|----------|-------|
| Database | `intelliattend_school` on the droplet |
| Alembic head | `0053_institution_clients` |
| Cache | Redis (`intelliattend-redis-prod`) |
| Firebase | Auth + FCM only, project `intelliattend-3745-prod` |
| Backups | `/root/db-backups` on the droplet (outside the deploy tree) |

The old project `intelliattend-a2564` is now development-only.

### Redis (NOT installed)
| Property | Value |
|----------|-------|
| Status | **NOT INSTALLED** |
| Service | `redis.service` not found |
| Binary | `redis-server` not found |

**Note**: Redis is not installed on the server. Backend handles Redis being unavailable gracefully.

---

## 5. Network & Reverse Proxy

### Cloudflare Tunnel
| Property | Value |
|----------|-------|
| Status | Running (systemd) |
| Tunnel ID | `47055203-0f0f-4b87-9d8b-115e2891be9e` |
| Config | `/etc/cloudflared/config.yml` |

**Routing**:
- `api.intelliattend.app` → `http://localhost:8000` (backend)

### Nginx
| Property | Value |
|----------|-------|
| Status | Running (systemd) |
| Port | 80 |
| Purpose | Serves admin portal only |

**Sites**:
- `dashboard.intelliattend.app` → `/opt/intelliattend/admin-portal/` (static files)

**Note**: Nginx is NOT used as reverse proxy for the API. Cloudflare Tunnel handles that.

### UFW Firewall
| Port | Source | Purpose |
|------|--------|---------|
| 22/tcp | Anywhere | SSH |
| 80/tcp | Anywhere | HTTP (Nginx) |
| 443/tcp | Anywhere | HTTPS |

---

## 6. Application Code

### Repository
| Property | Value |
|----------|-------|
| Location | `/opt/intelliattend/` |
| Branch | `school-main` |
| Git Status | Clean (on latest commit) |

### Key Files
| File | Status |
|------|--------|
| `/opt/intelliattend/.env` | ✅ Exists (production config) |
| `/opt/intelliattend/backend/.env` | ❌ Missing |
| `/opt/intelliattend/backend/serviceAccountKey.json` | ✅ Exists (mounted to container) |
| `/opt/intelliattend/docker-compose.yml` | ✅ Exists (base compose) |
| `/opt/intelliattend/docker-compose.prod.yml` | ❌ Missing |

---

## 7. Monitoring & Observability

| Service | Status |
|---------|--------|
| Sentry | ✅ Configured (DSN in env) |
| Prometheus | ❌ Not deployed |
| Grafana | ❌ Not deployed |
| Loki | ❌ Not deployed |
| Jaeger | ❌ Not deployed |

---

## 8. Backups

| Type | Status |
|------|--------|
| Database backups | ❌ None (PostgreSQL unused, Firestore has its own backups) |
| Container backups | ❌ None |
| Code backups | Git repository |

---

## 9. Issues Found

### Critical
1. **Backend uses Firestore, not PostgreSQL** - Architecture mismatch with local development
2. **No Redis installed** - Backend handles gracefully but features may be limited
3. **No database backups** - PostgreSQL exists but is empty/unused

### High
4. **No docker-compose.prod.yml** on server - Deploy workflow references missing file
5. **No backend/.env** on server - Environment passed via `docker run` flags
6. **Old stopped container** (`ecstatic_burnell`) - Unknown purpose, should be cleaned up

### Medium
7. **Nginx only serves admin portal** - API goes through Cloudflare Tunnel directly
8. **No log rotation** on Docker container
9. **No monitoring deployed** - Only Sentry configured

---

## 10. Architecture Diagram

```
Internet
    │
    ▼
Cloudflare (CDN/WAF/Tunnel)
    │
    ├── api.intelliattend.app ──→ cloudflared ──→ localhost:8000
    │                                                    │
    │                                           ┌────────┴────────┐
    │                                           │  Backend Container │
    │                                           │  (uvicorn × 1)    │
    │                                           └────────┬────────┘
    │                                                    │
    │                                           ┌────────┴────────┐
    │                                           │  Cloud Firestore  │
    │                                           │  (Google Cloud)   │
    │                                           └─────────────────┘
    │
    └── dashboard.intelliattend.app ──→ Nginx ──→ /opt/intelliattend/admin-portal/
```

---

## 11. Recommendations

### Immediate
1. **Clarify architecture**: Should production use Firestore or PostgreSQL?
2. **Clean up old container**: Remove `ecstatic_burnell`
3. **Add docker-compose.prod.yml** to server for consistent deployments

### Short-term
4. **Add Redis** if needed for WebSocket backplane
5. **Set up Firestore backups** (Google Cloud native backups)
6. **Add log rotation** to Docker container

### Long-term
7. **Migrate to PostgreSQL** if desired (major effort)
8. **Deploy monitoring stack** (Prometheus + Grafana)
9. **Implement zero-downtime deployment**
