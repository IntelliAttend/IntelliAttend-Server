# IntelliAttend Infrastructure Reference

## Server (DigitalOcean)
- **Droplet**: 68.183.83.100 (s-2vcpu-2gb, blr1)
- **Docker**: `intelliattend-backend` container, port 8000
- **Cloudflare Tunnel**: `intelliattend-prod` → localhost:8000
- **API URL**: https://api.intelliattend.app

## Repos & Deployment

### IntelliAttend-Server (school-main)
- **Deploy**: push to school-main → deploy-do.yml → DigitalOcean
- **Docker**: `docker run` with env-file + volume mounts
- **Secrets**: ENV_FILE_PROD (full .env), DEPLOY_KEY, DO_HOST, DO_SSH_KEY

### IntelliAttend-SmartBoard (school-main)
- **Deploy**: push to school-main → auto-deploy.yml → GitHub Releases + server upload
- **Secrets**: DEPLOY_KEY (must match server), FIREBASE_*, SSL_PIN_FINGERPRINT

### IntelliAttend-AdminPanel (school-main)
- **Deploy**: push to school-main → deploy.yml → Cloudflare Pages
- **Project**: `intelliattend-admin` (NOT `intelliattend-admin-school-main`)
- **Domains**: dashboard.intelliattend.app, intelliattend-admin.pages.dev
- **Secrets**: CLOUDFLARE_API_TOKEN, CLOUDFLARE_ACCOUNT_ID, VITE_FIREBASE_*

## Required Environment Variables (Server)

### Critical (app won't work without these)
| Variable | Value | Where |
|----------|-------|-------|
| DATABASE_URL | postgresql+asyncpg://intelliattend:***@localhost:5432/intelliattend_school | ENV_FILE_PROD |
| REDIS_URL | redis://localhost:6379 | ENV_FILE_PROD |
| JWT_SECRET | (random hex 32) | ENV_FILE_PROD |
| FIREBASE_PROJECT_ID | intelliattend-a2564 | ENV_FILE_PROD |
| GOOGLE_APPLICATION_CREDENTIALS | /app/firebase-credentials.json | ENV_FILE_PROD |
| DEPLOY_KEY | (random hex 32, must match SmartBoard secret) | Docker -e flag |

### Important (features won't work without these)
| Variable | Value | Where |
|----------|-------|-------|
| QR_SECRET_KEY | (random hex 32) | ENV_FILE_PROD |
| RESET_TOKEN_SECRET | (random hex 32) | ENV_FILE_PROD |
| R2_ACCOUNT_ID | fc8a21dba62ac64063637a1bb41ad974 | ENV_FILE_PROD |
| R2_ACCESS_KEY_ID | b880bcec302e040194afd7fd50fd226c | ENV_FILE_PROD |
| R2_SECRET_ACCESS_KEY | (see password manager) | ENV_FILE_PROD |
| METRICS_AUTH_TOKEN | (random hex 32) | ENV_FILE_PROD |

## Health Endpoints

| Endpoint | Checks | Used By |
|----------|--------|---------|
| GET /health | Server process alive | Server deploy CI |
| GET /health/ready | PostgreSQL + Redis | SmartBoard upload CI |
| GET /health/live | K8s liveness probe | Load balancer |

## Common Failure Modes

1. **DEPLOY_KEY not set** → CI upload returns 503
2. **DEPLOY_KEY mismatch** → CI upload returns 401
3. **Firebase credentials missing** → /api/v1/auth/status returns error
4. **Filesystem permissions** → CI upload returns 500 (Permission denied)
5. **Redis down** → /health/ready returns 503 (but uploads still work)
6. **Cloudflare project name wrong** → Deploy fails with "project does not exist"
