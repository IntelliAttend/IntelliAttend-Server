# IntelliAttend — Local Production-Parity Staging Stack

A Docker stack on a developer laptop that mirrors the **production droplet
architecture** (same images, healthchecks, limits, logging policy, Redis
flags) while running an **isolated clone of the production database**.
Purpose: reproduce production behaviour locally before anything reaches
`school-dev` / `school-main`.

Owner/approver for anything touching this stack: **@BalaSeethaRamanjaneyulu**.

---

## 1. Architecture (prod parity)

```
PRODUCTION (droplet)                    LOCAL STAGING (this stack)
---------------------                   --------------------------
Cloudflare Tunnel                        (no tunnel — localhost only)
   |                                        |
API container  :8000                     api-staging  :8000  (same Dockerfile,
  python:3.11-slim, 4 workers,             uvicorn, healthcheck, 2CPU/1G,
  non-root, 2CPU/1G limits,                json-file logs 10m x 3)
  json-file 10m x 3
   |                                        |
Postgres 16  (host service :5432)        db-staging (postgres:16-alpine)
   |                                        |  :5433 on host / 5432 internal
Redis 7 container (internal only,        redis-staging (identical command:
  requirepass, appendonly, 512MB)          requirepass, appendonly, 512MB)
                                           internal only — NOT on host

database: intelliattend_school           database: intelliattend_school_staging
  (live prod data)                         (first boot restores
                                            backup/intelliattend_school.dump)
```

Deliberate differences (each documented in `docker-compose.staging.yml`):

| Difference | Why |
|---|---|
| Postgres as container, port **5433** | Laptop must not assume a host install; this machine already runs native PG **18 on 5432** |
| `restart: unless-stopped` | A laptop must not resurrect stacks at boot; prod `always` = server |
| `serviceAccountKey.json` via whole-dir mount | `./backend` is mounted read-only at `/app/hostbackend`; `GOOGLE_APPLICATION_CREDENTIALS` points inside it. Key present → real Firebase creds; key absent (clones without the vault key) → path doesn't exist → Application-Default fallback, API still boots. A *file* mount would become a directory on missing sources and crash `firebase.py`. |
| No tunnel / LAN exposure | Everything stays on localhost |

Everything else — images, healthchecks, `deploy.resources` limits, log
rotation, `extra_hosts`, Redis flags — matches `docker-compose.prod.yml`.

## 2. Prerequisites

- Docker Desktop (data dir: `D:\DockerData`) with WSL2 backend running
  (`docker info` succeeds).
  - If `docker info` fails: finish the pending **reboot**; if WSL still
    reports virtualization off → BIOS → enable **Intel VT-x /
    Virtualization Technology**.
- The repo checkout at `D:\IntelliAttend-Staging\IntelliAttend-Server`.
- Ports free: **8000, 5433, 6379** (6379 is not published — reserved for
  awareness), frontend **5173**.

## 3. Quick start

```powershell
# one-time: generates backend/.env.staging with fresh random secrets
scripts\staging-setup.ps1

# build + start (first boot auto-restores the prod dump)
docker compose -f docker-compose.staging.yml --env-file backend/.env.staging up --build -d

# apply alembic migrations (dump is stamped at 0042 = code head, no-op on a
# fresh clone — the step exists so older snapshots still upgrade cleanly)
scripts\staging-migrate.ps1

# health, resources, restored row counts (exit 0 = healthy)
scripts\staging-status.ps1
```

> Every compose command must pass `--env-file backend/.env.staging` —
> it supplies `${POSTGRES_PASSWORD}` / `${REDIS_PASSWORD}` interpolation.
> The scripts do this for you.

## 4. Ports & names

| Thing | Value |
|---|---|
| API | `http://localhost:8000` — `/api/v1/health` (compose healthcheck), `/health` (full + `env` self-report), `/health/ready` (pg+redis, 503 when degraded). Health router mounts **without** the `/api/v1` prefix (main.py:581). |
| Postgres (host tooling) | `localhost:5433`, db `intelliattend_school_staging`, user `intelliattend` |
| Postgres (container↔container) | `db-staging:5432` |
| Redis | container-only `redis-staging:6379` (password auth) |
| Compose project | `intelliattend-staging` (volumes/networks isolated) |
| Containers | `intelliattend-{api,db,redis}-staging` |
| AdminPanel dev | `http://localhost:5173` → `VITE_API_BASE_URL=http://localhost:8000`, `VITE_WS_URL=ws://localhost:8000/ws` |

`ENVIRONMENT=staging` is intentional: `!= "development"` disables the
dev-only routes (`app/api/dev.py`), `!= "production"` keeps non-prod
logging/tracing, and `/health/ready` self-reports `env=staging`.

## 5. Data lifecycle

| Action | Command | What happens |
|---|---|---|
| First boot / fresh clone | `... up --build -d` | Empty volume → `staging-init-restore.sh` restores the prod dump |
| Apply migrations | `scripts\staging-migrate.ps1` | `alembic upgrade head` in a one-off api container (no-op when the dump is already stamped `0042`; retries while db initializes) |
| Verify | `scripts\staging-status.ps1` | Health + `users` / table counts |
| Reset to snapshot | `scripts\staging-reseed.ps1` | `down -v` → `up --build` → auto-restore → migrations → health wait (type `RESEED`) |
| Backup staging | `scripts\staging-backup.ps1` | `pg_dump -Fc` → `D:\IntelliAttend-Staging-Backups\` (byte-safe `docker cp`) |

The snapshot: `backup/intelliattend_school.dump` (8.18 MB custom format,
production backup of 2026-10-27 08:30 — replaced the stale 2026-08-02 repo
snapshot; the archived old file lives in `D:\IntelliAttend-Staging-Backups\`.
Even fresher live dumps via SSH still need vault access from Bala).

## 5b. Frontend (production-parity serving)

Production serves the AdminPanel as a **static build** (droplet
`/opt/intelliattend/admin-portal/` behind Cloudflare/Caddy) — no HMR, no
dev server. Staging mirrors that with Vite's preview mode:

```powershell
cd D:\IntelliAttend-Staging\IntelliAttend-AdminPanel
npm run build        # tsc + vite build (VITE_API_BASE_URL is baked in)
npx vite preview --host 127.0.0.1 --port 5173 --strictPort
# ^ bind IPv4 explicitly — Windows/WSL `wslrelay` can hijack ::1 and break
#   localhost even when the API itself is healthy (kill wslrelay if it reappears)
```

`.env.local` must contain `VITE_API_BASE_URL=http://localhost:8000` and
`VITE_WS_URL=ws://localhost:8000/ws` **before the build** — the built
bundle calls the API with absolute URLs, so no dev proxy is involved
(deep routes work via SPA fallback).

For frontend development (HMR) swap `preview` for `npm run dev` — same
port, same env; only the serving mechanism differs.

## 6. Security rules (staging is still production data)

- `backend/.env.staging` is **gitignored** (`.env.*` except `*.example`).
  Never commit it, never paste its values into tickets/PRs — the machine's
  `gitleaks` + CI gate every push.
- Secrets are **fresh random values generated locally** by
  `staging-setup.ps1`. They are never production values; the setup script
  refuses to write content containing any production host/IP marker
  (`68.183.83.100`, `*.intelliattend.app`, …).
- The dump contains **real production rows** (password hashes, tokens) —
  treat backups in `D:\IntelliAttend-Staging-Backups` like production
  artifacts; do not share.
- Off by default on staging: SMTP, WhatsApp/OpenWA, ClamAV, R2, OTEL,
  GlitchTip — nothing external is ever messaged or billed.

## 7. Firebase key (gitignored, obtained locally)

The API **boots without** `backend/serviceAccountKey.json`
(`app/core/firebase.py` falls back to Application Default and logs a
warning) — but Firebase token verification (WS auth / login) fails until
the real key is present (copy from the `Remote_Server_Backup` configs or
Bala's vault; gitignored, never committed).

When the key exists at `backend/serviceAccountKey.json`, it is picked up
automatically: `./backend` is bind-mounted read-only at
`/app/hostbackend` and `GOOGLE_APPLICATION_CREDENTIALS` points at
`/app/hostbackend/serviceAccountKey.json`. Just recreate the API:

```powershell
docker compose -f docker-compose.staging.yml --env-file backend/.env.staging up -d api-staging
```

## 8. Troubleshooting

| Symptom | Fix |
|---|---|
| `docker: error during connect` / `WSL` errors | Reboot (CBS pending); then BIOS → VT-x if WSL still complains |
| Compose: `POSTGRES_PASSWORD ... run scripts/staging-setup.ps1` | Run `scripts\staging-setup.ps1` (env file missing or empty) |
| Port already in use (8000/5433) | `Get-NetTCPConnection -LocalPort 8000 -State Listen` — native PG18 owns **5432 only**, do not stop it |
| API restart-loop, Firebase errors | Check logs: `... logs api-staging`; missing key is a warning, not fatal — look for other errors |
| Restore errors on first boot | `... logs db-staging`; `pg_restore ... \|\| true` tolerates object-exists noise (same as prod `backup/init-db.sh`) |
| Frontend CORS errors | `CORS_ORIGINS` must contain `http://localhost:5173` (setup script sets it) |
| 500s: `column ... does not exist` / `relation ... does not exist` | Migrations not yet applied after restore → `scripts\staging-migrate.ps1` |
| Want a clean slate | `scripts\staging-reseed.ps1` |

## 9. Out of scope (needs Bala / vault)

- Cloudflare Tunnel / LAN URL for other devices (kept localhost-only).
- Fresh DB dumps over SSH (`DO_SSH_KEY`), Firebase service-account key,
  R2/SMTP credentials.
- Prod credential rotation (tracked in `SECRETS-ACCESS-AUDIT.md`).
