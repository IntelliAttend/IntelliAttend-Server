# IntelliAttend CI/CD Guide

This document explains the deployment pipeline for the IntelliAttend Backend.

## Deployment Architecture

**Production** runs on a Linux PC behind Cloudflare tunnel using Docker Compose.

```
GitHub (source) → git pull on Linux server → docker compose up -d --build
```

There is no GCP Cloud Run, no GCR, no Workload Identity Federation.

---

## Manual Deploy (Current Process)

### On the Linux server:

```bash
cd IntelliAttend-Server
git pull origin main
docker compose -f docker-compose.prod.yml up -d --build spatial-auth-backend
```

### Check deployment:

```bash
docker compose -f docker-compose.prod.yml ps
docker compose -f docker-compose.prod.yml logs -f spatial-auth-backend
curl -I https://intelliattend.balaseetharamanjaneyulu.com/api/v1/health
```

---

## GitHub Actions (Automated CI)

Two workflows exist in `.github/workflows/`:

### `deploy-backend.yml` — GCP Cloud Run (blocked)
- Professional CI/CD pipeline targeting GCP Cloud Run
- **BLOCKED** — requires GCP secrets (`GCP_SA_EMAIL`, `GCP_WIF_PROVIDER`) to be set in GitHub
- Not used until infrastructure migrates from Docker Compose to Cloud Run

### `deploy-presence.yml` — Presence Service CI/CD
- Builds and deploys the Python presence service

---

## Rollback

On the Linux server:

```bash
cd IntelliAttend-Server
git log --oneline -5           # find the previous commit
git checkout <previous-sha>
docker compose -f docker-compose.prod.yml up -d --build spatial-auth-backend
```

---

## Monitoring Deployments

- **Grafana:** `http://<linux-ip>:3000` (CPU, memory, request latency, error rate)
- **Logs:** `docker compose -f docker-compose.prod.yml logs -f spatial-auth-backend`
- **Errors:** GlitchTip at `http://<linux-ip>:9000`
- **Health check:** `curl https://intelliattend.balaseetharamanjaneyulu.com/api/v1/health`

---

## Environment Variables

Set in `backend/.env` on the Linux server. Key variables:

| Variable | Production Value |
|----------|-----------------|
| `ENVIRONMENT` | `production` |
| `REDIS_URL` | `redis://redis-cache:6379/0` |
| `CORS_ORIGINS` | Includes `https://intelliattend.balaseetharamanjaneyulu.com` |
