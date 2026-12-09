# IntelliAttend Production Deployment Inconsistency Report

> **Status update (2026-11-24):** This is a historical incident report from 2026-07-17.
> It is **no longer accurate**. `DO_HOST` and `DO_SSH_KEY` are configured, and production
> runs PostgreSQL-backed code on the droplet (`68.183.83.100`), not the Firestore version
> described below. Keep this file only as incident history; do not use it as current state.

**Date**: 2026-07-17  
**Status**: RESOLVED (historical — see note above)

---

## Executive Summary

The production server is running an **OLD Firestore-based version** of the backend. The current codebase (on `school-main` branch) uses PostgreSQL exclusively. The automated deployment has **never succeeded** because the `DO_HOST` GitHub Secret is empty.

---

## Root Cause Analysis

### Finding 1: Deploy Workflow Cannot Run

```
GitHub Actions Log (2026-07-17T08:12:44Z):
  DO_HOST: <empty>
  Error: ssh: Could not resolve hostname : Name or service not known
  Status: FAILED
```

The `DO_HOST` secret is not configured in GitHub. The deploy workflow cannot SSH into the server.

### Finding 2: Server Running Old Code

| Component | Server (Production) | Repository (school-main) |
|-----------|---------------------|--------------------------|
| Database | Cloud Firestore | PostgreSQL |
| requirements.txt | `# sqlalchemy and mysql-connector removed` | `asyncpg>=0.29.0`, `sqlalchemy>=2.0` |
| firebase.py | `from google.cloud.firestore import AsyncClient` | Uses SQLAlchemy async |
| config.py | `DATABASE_URL: str \| None = None` (optional) | `DATABASE_URL: str` (required) |
| main.py | `Database: Cloud Firestore` | `Database: PostgreSQL` |

### Finding 3: Server Git State

```
Server branch: main
Server commit: b51281d (old Firestore-based code)
Server remote: origin (GitHub, but cannot fetch - no auth)
```

The server was manually deployed from `main` branch at some point, and has never received an update via the automated workflow.

---

## What Happened

1. **Initial deployment**: Server was set up with Firestore-based code from `main` branch
2. **PostgreSQL migration**: Code was migrated to PostgreSQL on `school-main` branch
3. **Deploy workflow created**: `deploy-do.yml` triggers on `school-main` pushes
4. **Deploy workflow failed**: `DO_HOST` secret was never configured
5. **Result**: Production still running old Firestore code

---

## Required Actions

### Immediate (Phase A)

1. **Set `DO_HOST` GitHub Secret** to `68.183.83.100`
2. **Set `DO_SSH_KEY` GitHub Secret** with the SSH private key
3. **Verify secrets are configured** in GitHub repository settings

### After Secrets Configured (Phase B)

4. **Push code to `school-main`** to trigger deployment
5. **Verify deployment succeeds** via GitHub Actions logs
6. **Verify backend reports PostgreSQL** in health endpoint

---

## Risk Assessment

| Risk | Severity | Mitigation |
|------|----------|------------|
| Production running old code | HIGH | Deploy workflow will fix when secrets are set |
| No DATABASE_URL configured | HIGH | Will be set by deploy workflow |
| Firestore dependencies in old code | MEDIUM | Will be replaced by PostgreSQL code |
| No Redis installed | LOW | Backend handles gracefully |

---

## Architecture After Fix

```
Clients
    │
Cloudflare Tunnel
    │
Backend API (PostgreSQL)
    │
PostgreSQL (intelliattend_school)
    │
DigitalOcean SSD
```

---

## Verification Checklist

After deployment:
- [ ] `curl https://api.intelliattend.app/health` shows `"database":"PostgreSQL"`
- [ ] `DATABASE_URL` is set in container environment
- [ ] No Firestore references in running container
- [ ] PostgreSQL tables exist and have data
- [ ] Backend connects to PostgreSQL successfully
