# IntelliAttend CI/CD Guide — Server

How code moves from a laptop to staging and production.
For the developer steps, read [`../DEVELOPER_WORKFLOW.md`](../DEVELOPER_WORKFLOW.md).

## Deployment architecture

Production runs on a Linux droplet behind Cloudflare tunnel using Docker Compose:

```
GitHub (school-main) → Actions guard → SSH to droplet → backup → rsync → docker compose up -d --build
```

There is **no** GCP Cloud Run, no GCR and no Workload Identity Federation.
Older docs describing `deploy-backend.yml` / `deploy-presence.yml` were removed —
those workflows do not exist in this repo.

## Workflows

| File | Trigger | Job |
|---|---|---|
| `ci.yml` | push + PR to `school-main`, `school-dev` | **light** on every PR and `school-dev` push: lint, mypy (advisory), SQLite tests, gitleaks. **heavy** only on `school-main` push: tenant-isolation, RLS rehearsal, Docker build, env audit. Plus `integration-guard`, `school-main-guard`, `backport` and **`production-deploy`** as the final job. |
| `deploy-staging.yml` | push to `school-dev` touching `backend/**`, staging compose or smoke script; also manual dispatch | deploy to isolated staging droplet, migrate, health check, smoke suite |
| `deploy-do.yml` | **manual dispatch only**, requires typing `DEPLOY` | emergency production path; normal deploys never use this file |
| `security.yml` | PR to both branches, push to `school-main`, weekly | pip-audit + CodeQL |
| `release.yml` | `v*` tags | GitHub Release + container image |
| `ops-shell.yml` | manual only | operator shell |

## 1. Local gate (first, always)

```bash
./scripts/local_ci.sh
```

It mirrors the real `ci.yml` checks. Strict mode fails if Docker, gitleaks or
the RLS rehearsal cannot run. `--fast` is for iteration only and is **not** a
green gate. See the script header for setup.

## 2. Staging gate

Merging to `school-dev` (backend changes) deploys automatically to the isolated
staging droplet: API on `:8001`, its own Firebase project and database, synthetic
data only. The smoke suite must be green before you open the promotion PR.
See `../architecture/ENVIRONMENT_SEPARATION.md` and `../runbooks/STAGING_DROPLET.md`.

## 3. Production deploy

Normal production deploys are the **last job of `ci.yml`**, triggered by the
push to `school-main`. It has `needs:` on `school-main-guard`, `tenant-isolation`,
`rls-cutover`, `build` and `env-separation`, so it cannot start unless every
gate passed. There is no second workflow and no `workflow_run` in the normal path.

`deploy-do.yml` is now an **emergency manual-only** workflow: it requires a
`workflow_dispatch` with the literal input `DEPLOY` and a `school-main` ref.
Use it only when the CI chain is genuinely unavailable.

The deployment steps:

1. verifies PR discipline (merge from `school-dev`, or a `(#hotfix)` subject);
2. takes a pre-deploy database backup outside `/opt/intelliattend` as the
   `postgres` OS user over the local socket (FORCE RLS blocks the app role);
3. syncs code to the droplet, builds and starts the stack;
4. runs the health check.

Production migrations are **manual** after a successful deploy, in the prod
container: `alembic upgrade head`. A brand-new empty database needs the
structure bootstrap first (`python backend/scripts/bootstrap_empty_db.py`).

### Manual deploy (used while Actions is unavailable)

```bash
# on the Linux production server
cd ~/IntelliAttend-Server
git fetch origin && git checkout school-main && git pull --ff-only origin school-main
docker compose -f docker-compose.prod.yml up -d --build spatial-auth-backend
docker compose -f docker-compose.prod.yml ps
curl -I https://intelliattend.balaseetharamanjaneyulu.com/api/v1/health
```

Use the full checklist in `../DEVELOPER_WORKFLOW.md` §5.

## 4. Rollback

```bash
git log --oneline -5              # find the previous good commit
git checkout <previous-sha>
docker compose -f docker-compose.prod.yml up -d --build spatial-auth-backend
```

Recovery details: `../RECOVERY_RUNBOOK.md`, `../INCIDENT_RUNBOOKS.md`.

## 5. Secrets and environments

| Environment | Secrets source |
|---|---|
| local dev | gitignored local `.env` |
| staging | GitHub secrets `ENV_FILE_STAGING`, `FIREBASE_CREDENTIALS_STAGING`, `STAGING_SSH_KEY`, written to the staging droplet |
| production | GitHub secrets `ENV_FILE_PROD`, `FIREBASE_CREDENTIALS_PROD`, `DO_SSH_KEY`, `DO_HOST`; values live on the droplet |

Never copy a production key or dump to a laptop or staging. No credential value
belongs in a tracked file. `python3 scripts/audit_environment_separation.py`
enforces this in local CI and in GitHub CI.

## 6. Current incident: GitHub Actions billing

As of 2026-11-28, all Actions jobs fail in seconds with
*"The job was not started because recent account payments have failed or your
spending limit needs to be increased."*

Consequences: no PR gate, no staging auto-deploy, no production auto-deploy and
no backport bot. GitHub Free private repos have no native branch protection, so
the CI jobs *were* the discipline layer. Until billing is restored, use the
manual path and the human checklist, and record every deploy.

Tracked work: INT-73 (CI/CD trust repair), INT-72 (deploy isolation),
INT-24 (blocking gates). Do not duplicate — link.

## 7. Monitoring

- Grafana on the server: CPU, memory, latency, error rate
- `docker compose -f docker-compose.prod.yml logs -f spatial-auth-backend`
- GlitchTip for errors
- `curl https://intelliattend.balaseetharamanjaneyulu.com/api/v1/health`

_Config values and their environment separation rules:
`../architecture/ENVIRONMENT_SEPARATION.md`._
