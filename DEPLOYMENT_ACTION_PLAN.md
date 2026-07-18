# IntelliAttend Production Deployment Plan

**Date**: 2026-07-17  
**Status**: Ready for execution

---

## Current State (Verified)

| Component | Local (Development) | Production (Server) |
|-----------|--------------------|--------------------|
| Database | PostgreSQL `intelliattend_school` | PostgreSQL `intelliattend` (EMPTY) |
| Tables | 53 tables, 68,000+ rows | 0 tables |
| Backend Code | PostgreSQL-based (`school-main`) | Firestore-based (old `main`) |
| Deploy Status | N/A | NEVER SUCCEEDED |

**Key Fact**: Local PostgreSQL contains all production data. Production server needs to be updated.

---

## Phase 1 — Repair CI/CD Pipeline

### 1.1 Configure Missing GitHub Secrets

The workflow requires these secrets that are **NOT configured**:

```
DO_HOST          = 68.183.83.100
DO_SSH_KEY       = <SSH private key content>
DATABASE_URL     = postgresql+asyncpg://intelliattend:<password>@localhost:5432/intelliattend_school
REDIS_PASSWORD   = <redis password if needed>
JWT_SECRET       = <production JWT secret>
RESET_TOKEN_SECRET = <production reset token secret>
QR_SECRET_KEY    = <production QR secret>
POSTGRES_PASSWORD = <postgresql password>
ADMIN_PASSWORD   = <admin password>
METRICS_AUTH_TOKEN = <metrics token>
```

### 1.2 Verify Workflow Configuration

Current workflow triggers on:
- Branch: `school-main` ✅
- Paths: `backend/**`, `docker-compose.prod.yml`, `.github/workflows/deploy-do.yml` ✅

### 1.3 Test SSH Connectivity

After setting secrets, verify GitHub Actions can SSH:
```
gh workflow run deploy-do.yml --ref school-main
```

---

## Phase 2 — Deploy PostgreSQL Backend

### 2.1 Pre-Deployment Backup

Before deploying, backup the local database:
```bash
pg_dump -U intelliattend -d intelliattend_school | gzip > local_backup_$(date +%Y%m%d).sql.gz
```

### 2.2 Deploy Code

Push to `school-main` to trigger deployment:
```bash
git push origin school-main
```

### 2.3 Verify Deployment

Check health endpoint:
```bash
curl https://api.intelliattend.app/health
# Expected: "env":"production", "database":"PostgreSQL"
```

Check container environment:
```bash
ssh root@68.183.83.100 "docker exec intelliattend-backend env | grep DATABASE_URL"
# Expected: DATABASE_URL=postgresql+asyncpg://...
```

---

## Phase 3 — Migrate Data

### 3.1 Export Local Data

```bash
pg_dump -U intelliattend -d intelliattend_school -Fc > local.dump
```

### 3.2 Import to Production

```bash
scp local.dump root@68.183.83.100:/tmp/
ssh root@68.183.83.100 "pg_restore -U intelliattend -d intelliattend /tmp/local.dump"
```

### 3.3 Verify Data

```bash
ssh root@68.183.83.100 "sudo -u postgres psql -d intelliattend -c 'SELECT COUNT(*) FROM users;'"
# Expected: 1632
```

---

## Phase 4 — Functional Verification

### 4.1 Smoke Tests

- [ ] Login works
- [ ] Attendance flow works
- [ ] WebSocket connections work
- [ ] File uploads work
- [ ] Reports generate correctly

### 4.2 Rollback Plan

If deployment fails:
```bash
ssh root@68.183.83.100 "
  docker stop intelliattend-backend
  docker run -d --name intelliattend-backend \
    --restart unless-stopped \
    -p 8000:8000 \
    --env-file /opt/intelliattend/backend/.env \
    intelliattend-backend:previous
"
```

---

## Go-Live Checklist

- [ ] All GitHub Secrets configured
- [ ] SSH connectivity verified
- [ ] Local database backed up
- [ ] Production code deployed
- [ ] DATABASE_URL configured
- [ ] Health endpoint reports PostgreSQL
- [ ] Data migrated from local
- [ ] Smoke tests passed
- [ ] Sentry capturing errors
- [ ] Rollback plan documented

---

## Files Modified in This Session

| File | Change |
|------|--------|
| `.github/workflows/deploy-do.yml` | Rewritten to use docker-compose |
| `docker-compose.prod.yml` | Fixed configuration |
| `promtail/config.yml` | Created for monitoring |
| `backend/scripts/pg_backup.sh` | Enhanced for production |
| `scripts/validate-deployment.sh` | Created validation script |
| `PRODUCTION_INVENTORY.md` | Server inventory documented |
| `DEPLOYMENT_INCONSISTENCY_REPORT.md` | Root cause analysis |
