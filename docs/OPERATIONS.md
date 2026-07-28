# IntelliAttend — Operations Guide

How Docker, CI/CD, and deployment work. Read this before touching the server.

---

## Two Environments

| | Development (MacBook) | Production (DO Droplet) |
|---|---|---|
| **Host** | Your laptop | `68.183.83.100` |
| **Compose file** | `docker-compose.dev.yml` | `docker-compose.prod.yml` |
| **API container** | `intelliattend-api-dev` | `intelliattend-api-prod` |
| **Redis container** | `intelliattend-redis-dev` | `intelliattend-redis-prod` |
| **Image name** | `intelliattend-api:dev` | `intelliattend-api:prod` |
| **Port** | `8001` (host) → `8000` (container) | `8000` (host) → `8000` (container) |
| **Hot reload** | Yes (`--reload`) | No (4 workers) |
| **Code mounting** | `./backend/app` → `/app/app` (live) | Built into image |
| **Database** | Host Postgres via `host.docker.internal` | Host Postgres via `localhost` |
| **Redis auth** | None | Password-protected |
| **Restart policy** | `unless-stopped` | `always` |

**The rule:** Both environments run the **exact same Docker image** built from the **same Dockerfile** and the **same code on `school-main`**. The only differences are env vars, port, and worker count.

---

## How Docker Works

### The Dockerfile (`backend/Dockerfile`)

Multi-stage build:

```
Stage 1 (builder):  python:3.11-slim + gcc → installs pip packages to /install
Stage 2 (runtime):  python:3.11-slim + curl → copies packages from builder, copies app code
```

- Runs as non-root user `appuser` (UID 1000)
- Exposes port 8000
- Default CMD: `uvicorn main:app --host 0.0.0.0 --port 8000 --workers 4`
- Dev compose overrides CMD with `--reload` (single worker, watches for file changes)

### Compose Files

**`docker-compose.dev.yml`** — local development:
- Mounts `./backend/app` and `./backend/main.py` into the container for hot-reload
- Mounts `serviceAccountKey.json` read-only
- Connects to host Postgres via `host.docker.internal:host-gateway`
- Redis has no password (dev only)

**`docker-compose.prod.yml`** — production:
- Code is baked into the image (no volume mounts for source)
- Only `serviceAccountKey.json` and `logs/` are mounted
- Redis requires password (`${REDIS_PASSWORD}`)
- Higher resource limits (2 CPU / 1GB API, 1 CPU / 512MB Redis)

### `.dockerignore` (`backend/.dockerignore`)

Blocks sensitive and unnecessary files from entering the image:
- `serviceAccountKey.json`, `.env`, `*.db`, `*.pid`, `*.msi`
- `scripts/`, `tests/`, `docs/`, `__pycache__/`, `.venv/`

---

## Day-to-Day Operations

### Start the server (local)

```bash
# Option 1: via start.sh (recommended)
./start.sh

# Option 2: via Makefile
make up

# Option 3: direct docker compose
docker compose -f docker-compose.dev.yml up -d --build
```

`start.sh` will:
1. Start Docker Desktop if not running
2. Build and start containers
3. Wait for health check, print the URL

### Stop the server

```bash
docker compose -f docker-compose.dev.yml down --remove-orphans
# or
make down
```

### Rebuild after dependency changes

```bash
docker compose -f docker-compose.dev.yml up -d --build
# or
make rebuild
```

### View logs

```bash
# All services
docker compose -f docker-compose.dev.yml logs -f

# API only
docker compose -f docker-compose.dev.yml logs -f api

# Last 50 lines
docker compose -f docker-compose.dev.yml logs --tail 50 api
```

### Run tests inside the container

```bash
docker compose -f docker-compose.dev.yml exec api pytest /app/tests
# or
make test-backend
```

### Lint locally

```bash
cd backend && ruff check . && ruff format --check .
# or
make lint
```

### Clean up

```bash
make clean    # removes __pycache__, .pyc, .pytest_cache, etc.
make down     # stops and removes containers
docker volume prune  # removes unused volumes
```

---

## How Deployment Works

### The Pipeline

```
You push to school-main
        │
        ▼
   CI runs (ci.yml)
   ├── Lint (ruff check + format --check)
   ├── Type Check (mypy)
   ├── Test (pytest + coverage)
   ├── Security (bandit)
   └── Docker Build (verifies image builds)
        │
        ▼
   Deploy runs (deploy-do.yml)
   ├── Database backup (pg_dump)
   ├── Container backup (docker commit)
   ├── Pull latest code on server
   ├── Write .env from GitHub Secrets
   ├── docker compose build + up -d
   ├── Health check (30 attempts × 5s)
   ├── Verify deployment (logs + env check)
   ├── Rollback on failure (restores backup image)
   └── Cleanup old backups (keeps last 5)
```

### What triggers deployment

Only pushes to `school-main` that change files in:
- `backend/**`
- `docker-compose.prod.yml`
- `.github/workflows/deploy-do.yml`

### Rollback

Automatic on health check failure. The deploy workflow:
1. Commits the current running container as `intelliattend-backup:<timestamp>` before deploying
2. If health check fails, stops the new container and runs the latest backup image
3. Keeps the last 5 backup images, deletes older ones

### Manual rollback (if needed)

```bash
# SSH into production
ssh root@68.183.83.100

# See available backups
docker images intelliattend-backup

# Rollback to a specific backup
cd /opt/intelliattend
export COMPOSE_PROJECT_NAME=intelliattend-prod
export COMPOSE_FILE=docker-compose.prod.yml
docker compose down
docker run -d \
  --name intelliattend-api-prod \
  --restart unless-stopped \
  --network intelliattend-prod_intelliattend-net \
  --env-file /opt/intelliattend/backend/.env \
  -v /opt/intelliattend/backend/serviceAccountKey.json:/app/serviceAccountKey.json:ro \
  -v /opt/intelliattend/backend/logs:/app/logs \
  --memory 1g --cpus 2 \
  intelliattend-backup:<tag>
```

---

## CI Checks That Gate Merges

Every PR to `school-main` or `school-dev` must pass:

| Check | What it does | Fails the build if... |
|-------|-------------|----------------------|
| **Lint** | `ruff check` + `ruff format --check` | Code has lint errors or is not formatted |
| **Type Check** | `mypy app/` | Type errors in the codebase |
| **Test** | `pytest` with coverage (70% minimum) | Any test fails |
| **Security** | `bandit` security linter | High-severity security issues found |
| **Docker Build** | Builds the Docker image | Image fails to build |

All checks must pass before merging. There are no non-blocking checks.

---

## Environment Variables

### `.env` file (`backend/.env`)

Created from `.env.example`. Never committed to git (in `.gitignore`).

Key variables:
- `DATABASE_URL` — PostgreSQL connection string
- `REDIS_URL` — Redis connection string
- `JWT_SECRET` — Signs JWT tokens
- `QR_SECRET_KEY` — Signs QR tokens
- `GOOGLE_APPLICATION_CREDENTIALS` — Path to Firebase service account key

### Docker Compose overrides

The compose files override some `.env` values via the `environment` block:

| Variable | Dev (compose override) | Prod (compose override) |
|----------|----------------------|------------------------|
| `ENVIRONMENT` | `development` | `production` |
| `DEBUG` | `True` | `False` |
| `DATABASE_URL` | `host.docker.internal` | (from `.env`) |
| `REDIS_URL` | `redis://redis:6379` | (from `.env`) |

The compose `environment` block always wins over `.env`.

### Production `.env`

Written by the deploy workflow from GitHub Secrets. The `.env` file is **never** committed — it's generated fresh on every deploy.

---

## Server Access

### SSH

```bash
ssh root@68.183.83.100
```

### On the server

```bash
cd /opt/intelliattend

# Check container status
docker ps --filter "name=intelliattend"

# View logs
docker logs intelliattend-api-prod --tail 50 -f

# Rebuild manually
export COMPOSE_PROJECT_NAME=intelliattend-prod
export COMPOSE_FILE=docker-compose.prod.yml
docker compose up -d --build

# Check health
curl http://localhost:8000/api/v1/health

# Enter the container
docker exec -it intelliattend-api-prod bash
```

### What lives where

```
/opt/intelliattend/
├── backend/              # Application code (git clone)
│   ├── app/              # Python source
│   ├── main.py           # Entry point
│   ├── Dockerfile        # Multi-stage build
│   ├── .env              # Secrets (not in git)
│   ├── serviceAccountKey.json  # Firebase credentials (not in git)
│   └── logs/             # Application logs
├── docker-compose.prod.yml  # Production compose
├── backups/              # Database backups (auto-cleaned after 7 days)
├── monitoring/           # Prometheus config
├── grafana/              # Grafana dashboards
└── promtail/             # Log collection config
```

---

## Naming Convention

Everything follows a consistent pattern:

| Component | Dev | Production |
|-----------|-----|------------|
| Service key | `api` | `api` |
| Container | `intelliattend-api-dev` | `intelliattend-api-prod` |
| Image | `intelliattend-api:dev` | `intelliattend-api:prod` |
| Redis container | `intelliattend-redis-dev` | `intelliattend-redis-prod` |
| Network | `intelliattend-net` | `intelliattend-net` |
| Volume | `redis-data-dev` | `redis-data-prod` |

Docker Compose prepends the project name to networks and volumes:
- Dev: `intelliattend-server_intelliattend-net`, `intelliattend-server_redis-data-dev`
- Prod: `intelliattend-prod_intelliattend-net`, `intelliattend-prod_redis-data-prod`

---

## Troubleshooting

### Container won't start

```bash
# Check logs
docker logs intelliattend-api-dev --tail 50

# Common causes:
# - Port already in use → change port mapping or stop conflicting container
# - Missing .env file → copy .env.example to .env
# - Missing serviceAccountKey.json → place it in backend/
# - Database not running → start local Postgres
```

### Health check fails

```bash
# Check if the API responds
curl http://localhost:8001/api/v1/health

# Check container health status
docker inspect intelliattend-api-dev --format '{{.State.Health.Status}}'

# Check logs for startup errors
docker logs intelliattend-api-dev 2>&1 | grep -i error
```

### Hot reload not working (dev)

The dev compose mounts `./backend/app` into the container. If changes aren't detected:

```bash
# Restart the container
docker compose -f docker-compose.dev.yml restart api

# Full rebuild
docker compose -f docker-compose.dev.yml up -d --build
```

### Production deploy fails

1. Check the GitHub Actions log for the specific failing step
2. SSH into the server and check container logs
3. If rollback was triggered, the previous version is running:
   ```bash
   docker ps --filter "name=intelliattend"
   docker logs intelliattend-api-prod --tail 50
   ```
4. If no backup exists, manually rebuild:
   ```bash
   cd /opt/intelliattend
   export COMPOSE_PROJECT_NAME=intelliattend-prod
   export COMPOSE_FILE=docker-compose.prod.yml
   docker compose up -d --build
   ```

### Redis connection issues

```bash
# Dev: Redis has no auth
redis-cli -h localhost -p 6379

# Production: Redis requires password
redis-cli -h localhost -p 6379 -a $REDIS_PASSWORD
```

---

## GitHub Secrets Required

These secrets must be configured in the GitHub repo settings:

| Secret | Purpose |
|--------|---------|
| `DO_HOST` | Production server IP |
| `DO_SSH_KEY` | SSH private key for deployment |
| `DATABASE_URL` | Production PostgreSQL connection string |
| `JWT_SECRET` | JWT signing secret |
| `RESET_TOKEN_SECRET` | Password reset token secret |
| `QR_SECRET_KEY` | QR token signing secret |
| `REDIS_PASSWORD` | Production Redis password |
| `ADMIN_PASSWORD` | Admin account password |
| `DEPLOY_KEY` | Application deploy key |
| `METRICS_AUTH_TOKEN` | Prometheus metrics auth token |
| `R2_ACCOUNT_ID` | Cloudflare R2 account ID |
| `R2_ACCESS_KEY_ID` | R2 access key |
| `R2_SECRET_ACCESS_KEY` | R2 secret key |
