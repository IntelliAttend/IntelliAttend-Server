# IntelliAttend-Titan Server — Complete Production Hardening Report

> **Date:** 2026-06-15
> **Server:** Ubuntu 22.04, 8 GB RAM, 4 vCPUs
> **Domain:** `intelliattend.balaseetharamanjaneyulu.com`
> **CDN/WAF:** Cloudflare (Full Strict SSL)

---

## Table of Contents

1. [Configuration Hardening](#1-configuration-hardening)
2. [Reverse Proxy & SSL](#2-reverse-proxy--ssl)
3. [Server Hardening](#3-server-hardening)
4. [Backup & Disaster Recovery](#4-backup--disaster-recovery)
5. [Monitoring & Observability](#5-monitoring--observability)
6. [Secrets Management](#6-secrets-management)
7. [Redis Connectivity Fix](#7-redis-connectivity-fix)
8. [Container Naming & Branding](#8-container-naming--branding)
9. [Docker Infrastructure Cleanup](#9-docker-infrastructure-cleanup)
10. [Files Deleted](#10-files-deleted)
11. [System Architecture (Final State)](#11-system-architecture-final-state)
12. [Security Posture Summary](#12-security-posture-summary)
13. [Operational Details](#13-operational-details)
14. [Items Skipped / Not Required](#14-items-skipped--not-required)
15. [Key Metrics (Before vs After)](#15-key-metrics-before-vs-after)

---

## 1. Configuration Hardening

### 1.1 Environment Variable Security

Cryptographically strong passwords generated for every credential. Root `.env` and `backend/.env` both set to `chmod 600`.

| Secret | Purpose |
|--------|---------|
| `REDIS_PASSWORD` | Redis authentication |
| `GRAFANA_ADMIN_PASSWORD` | Grafana dashboard login |
| `GLITCHTIP_DB_PASSWORD` | GlitchTip PostgreSQL user |
| `GLITCHTIP_SECRET_KEY` | GlitchTip Django secret |
| `JWT_SECRET` | Auth token signing |
| `RESET_TOKEN_SECRET` | Password reset tokens |
| `QR_SECRET_KEY` | QR code generation |
| `METRICS_AUTH_TOKEN` | Prometheus → backend auth |

### 1.2 Backend Production Config

```
ENVIRONMENT=development  →  ENVIRONMENT=production
DEBUG=true               →  DEBUG=false
```

Removed `FIRESTORE_EMULATOR_HOST` (dev-only config).

### 1.3 Dockerfile Healthcheck

Added HEALTHCHECK probing `/api/v1/health` every 30s with 3 retries. Docker auto-restarts on failure.

### 1.4 Redis Production Config

Explicit bind with password auth, port restricted to `127.0.0.1`, AOF persistence enabled, resource limits applied.

---

## 2. Reverse Proxy & SSL

### 2.1 Nginx Production Config

Created `/etc/nginx/sites-available/intelliattend` with:
- Dual listen on ports 80/443 with TLSv1.2/1.3
- Cloudflare IP whitelist for real visitor IP
- Security headers (HSTS, XFO, XSS, CSP, Referrer-Policy)
- Gzip compression, 10 MB request limit, WebSocket passthrough
- Dev-api redirect to production domain

### 2.2 Cloudflare Origin Certificate

Replaced self-signed cert with Cloudflare Origin CA (15-year validity).

| Before | After |
|--------|-------|
| Self-signed (issuer: self) | CloudFlare, Inc. signed |
| Full mode only | Full (Strict) ready |
| 1 year validity | 15 years (auto-renewing) |

---

## 3. Server Hardening

### 3.1 UFW Firewall

| Port | Source | Purpose |
|------|--------|---------|
| 22/TCP | `192.168.0.0/24` | SSH (internal only) |
| 80/TCP | Anywhere | HTTP |
| 443/TCP | Anywhere | HTTPS |

### 3.2 Fail2ban

Two jails active: `sshd` (5 fails → 1hr ban) and `intelliattend-api` (10 suspicious requests → ban).

### 3.3 Docker Resource Limits

| Container | CPU | Memory |
|-----------|-----|--------|
| Backend API | 2 cores | 1 GB |
| Redis (app) | 0.5 | 256 MB |
| GlitchTip stack | 1 each | 512 MB |
| Loki | 1 | 512 MB |
| Prometheus | 0.5 | 512 MB |
| Grafana | 0.5 | 256 MB |
| Jaeger | 0.5 | 256 MB |
| Others | 0.25 | 128 MB |

### 3.4 Logrotate

App logs: daily, 7-day retention. Nginx logs: daily, 14-day retention.

---

## 4. Backup & Disaster Recovery

### 4.1 PostgreSQL Backup (GlitchTip)

Nightly `pg_dump` at 3 AM via cron inside the Docker container.

### 4.2 Firestore Backup Script

`backup-firestore.sh` exports all collections to GCS with 30-day retention. Cron scheduled 2 AM daily. Requires GCP service account key at `/home/anji/.gcp/firestore-backup-sa.json`.

**Status:** User indicated not required at this time.

---

## 5. Monitoring & Observability

| Service | Container | Port | Purpose |
|---------|-----------|------|---------|
| Prometheus | `titan-prometheus-prod` | 9090 | Metrics scraping (both targets UP) |
| Loki | `titan-loki-prod` | 3100 | Centralized log storage |
| Promtail | `titan-promtail-prod` | - | Docker log shipper (auto-discovers containers) |
| Grafana | `titan-grafana-prod` | 3000 | Dashboards (Prometheus + Loki datasources) |
| Jaeger | `titan-jaeger-prod` | 16686 | Distributed tracing (OTLP gRPC) |
| GlitchTip | `titan-glitchtip-prod` | 9000 | Error tracking (Sentry-compatible) |

---

## 6. Secrets Management

### 6.1 Secret Rotation

All application secrets regenerated with cryptographically secure random values. Old dev-stage defaults invalidated.

### 6.2 Firebase Credentials Fix

**Problem:** `firebase-credentials.json` was an empty directory, not a file. Backend crashed with `IsADirectoryError: [Errno 21] Is a directory`.

**Fix:**
1. Located valid JSON key (2397 bytes) from backup clone
2. Copied to `backend/firebase-credentials.json`, `chmod 600`
3. Added `GOOGLE_APPLICATION_CREDENTIALS` env var to compose
4. Added to `.dockerignore` to prevent directory being baked into image
5. Rebuilt Docker image

### 6.3 Hardcoded Secrets Audit

Zero hardcoded secrets found in Python source code.

---

## 7. Redis Connectivity Fix

**Problem:** Old password `XeRQ9sq9F+vjnRttu/h+WImyxuGWs5wk` contained `/` which broke URL parsing in `redis://` format.

**Error:** `Port could not be cast to integer value as 'XeRQ9sq9F+vjnRttu'`

**Fix:** Regenerated to URL-safe alphanumeric: `9PblhROeSFSdh0qxY6KIcrcPhGowxctfW0siRobNA`

---

## 8. Container Naming & Branding

| Old Name | New Name |
|----------|----------|
| `redis-cache-prod` | `thundering-bird-prod` |
| `spatial-auth-backend-prod` | `intelliattend-titan-api-prod` |
| `glitchtip-*-prod` | `titan-glitchtip-*-prod` |
| `loki-prod` | `titan-loki-prod` |
| `promtail-prod` | `titan-promtail-prod` |
| `grafana-prod` | `titan-grafana-prod` |
| `prometheus-prod` | `titan-prometheus-prod` |
| `jaeger-prod` | `titan-jaeger-prod` |

---

## 9. Docker Infrastructure Cleanup

- Consolidated all services on single `intelliattend-titan_intelliattend-prod-net` bridge network
- Removed orphaned networks from old compose projects
- Removed old monitoring compose file (functionality integrated into main compose)

---

## 10. Files Deleted (~350)

Deleted all development artifacts: test files (`tests/`, `test_*.py`), CI/CD (`.github/workflows/`), documentation (`docs/`, `ARCHITECTURE.md`, etc.), linting configs (`.flake8`, `.pre-commit-config.yaml`), environment templates (`.env.example`), Firebase emulator config, dev scripts (`backend/scripts/` ~200 files), dev Dockerfiles, Makefiles, mkdocs config, and AGENTS.md.

---

## 11. System Architecture (Final State)

```
Internet → Cloudflare (Full Strict) → Nginx → intelliattend-titan-api-prod
                                                         │
                                            ┌───────────┼───────────┐
                                            ▼           ▼           ▼
                                     thundering-    Firestore   Firebase
                                     bird-prod      (GCP)       Admin SDK
                                     (Redis)

Monitoring Stack (same server):
  titan-prometheus-prod  →  scrapes backend /metrics
  titan-loki-prod        ←  titan-promtail-prod (auto-discovers Docker logs)
  titan-grafana-prod     →  datasources: Prometheus + Loki
  titan-jaeger-prod      ←  OTLP traces from backend
  titan-glitchtip-prod   ←  error reports from backend
```

---

## 12. Security Posture Summary

| Layer | Measure | Status |
|-------|---------|--------|
| Network | UFW (3 ports only) | ✅ |
| Network | SSH restricted to 192.168.0.0/24 | ✅ |
| Network | Docker ports not publicly exposed | ✅ |
| TLS | Cloudflare Origin CA (Full Strict) | ✅ |
| TLS | TLSv1.2/1.3 with strong ciphers | ✅ |
| Headers | HSTS, CSP, XFO, XSS, Referrer | ✅ |
| Auth | JWT (64-char rotated secret) | ✅ |
| Auth | Redis password (URL-safe) | ✅ |
| Auth | Metrics bearer token | ✅ |
| Rate Limit | fail2ban (SSH + API) | ✅ |
| Resource | Docker CPU/memory limits | ✅ |
| Logging | logrotate + Loki aggregation | ✅ |
| Secrets | Zero hardcoded, `.env` chmod 600 | ✅ |

---

## 13. Operational Details

| Service | Internal URL |
|---------|-------------|
| Backend API | `http://127.0.0.1:8000` |
| Backend (public) | `https://intelliattend.balaseetharamanjaneyulu.com` |
| Grafana | `http://<server-ip>:3000` |
| GlitchTip | `http://<server-ip>:9000` |
| Prometheus | `http://<server-ip>:9090` |
| Jaeger | `http://<server-ip>:16686` |

---

## 14. Items Skipped

| Item | Reason |
|------|--------|
| Firestore backup service account | User indicated not required |
| GitHub Actions CI/CD | Intentionally deleted |
| Grafana alert notifications | Not configured |

---

## 15. Key Metrics

| Metric | Before | After |
|--------|--------|-------|
| Backend uptime | Crash-looping (3792 restarts) | Stable, healthy |
| Firebase connectivity | Broken | Authenticated |
| Redis connectivity | Broken | Connected |
| SSL/TLS | Self-signed | Cloudflare Origin CA |
| Monitoring | Partial | Full stack (Prometheus + Loki + Grafana + Jaeger + GlitchTip) |
| Firewall | Default (all open) | UFW (3 ports) |
| Rate limiting | None | fail2ban |
| Secrets | Hardcoded defaults | Rotated, chmod 600 |
