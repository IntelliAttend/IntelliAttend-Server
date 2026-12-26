> **📋 Team Protocol:** Before contributing, read the [TEAM_PROTOCOL.md](../../TEAM_PROTOCOL.md) for the complete development workflow, coding standards, and PR process.

---

# Contributing to IntelliAttend Server

## Branch Model

```
feature/* ──PR──▶ school-dev ─────────────▶ DEVELOPMENT
                       │                    · local MacBook dev stack
                       │ (validate on dev)   · local database (intelliattend_school_dev)
                       ▼
                 PR + green CI ──▶ school-main ──▶ PRODUCTION (droplet, port 8000)
```

- `school-dev` — integration branch. CI runs on every push; deployment to the dev
  machine is manual: `git pull` + `./scripts/dev-up.sh --migrate`.
- `school-main` — production. The deploy workflow's **guard job rejects direct
  non-merge pushes**; only PR merges reach the droplet.
- Staging (`deploy-staging.yml`) is **manual-dispatch only** and runs in an
  isolated directory with its own env file and database.

## Local Development (MacBook)

```bash
cp .env.dev.example .env.dev      # first run; review values
./scripts/dev-up.sh               # builds API + local Postgres (port 8001)
./scripts/dev-up.sh --migrate     # apply alembic migrations to the LOCAL db
./scripts/dev-up.sh --down        # stop
```

The dev stack never touches production credentials or the production database.

## How to Contribute

1. Branch from `school-dev`: `git checkout -b feat/... school-dev`
2. Push and open a **PR targeting `school-dev`** (CI: typecheck, lint, security, tests)
3. Validate on the local dev stack
4. Promote: PR `school-dev` → `school-main` (green CI required)

## Emergencies (#hotfix)

1. Minimal fix branched off `school-main`, commit message contains `(#hotfix)`
2. Push directly to `school-main` — guard allows merge-style/#hotfix commits
3. Port the fix into `school-dev` immediately via PR

## Mandatory base sync (no stale branches)

`school-dev` moves fast. Before any new work:

1. **Starting fresh:** `git checkout school-dev && git pull origin school-dev`, then
   `git checkout -b feat/<module-name>` (or `fix/<issue-name>`). Keep PRs small —
   target 1–3 days, not weeks.
2. **Existing WIP:** never rebase a shared branch. Run
   `git fetch origin && git merge origin/school-dev` into your feature branch and
   resolve conflicts conservatively. If a conflict touches `alembic/`, a tenant
   model, or core services, stop and ask the lead before resolving.
3. **Before pushing:** `ruff check .`, `python -m alembic heads` (exactly one
   head), and your module's targeted tests.
4. **Open the PR against `school-dev` only** and wait for green CI. Never target
   `school-main` directly; branch protection blocks it.

Post a two-line WIP note in the team channel before you start: what you're
building and your branch name. That is how overlapping work is caught early.

## Foundation guardrails (every PR)

`school-dev` now carries CI architecture tests for these. A PR that reintroduces an old pattern fails the build.

- **Time:** all "now" comes from `app.core.time.utc_now()`; `Clock`/`context_clock()` delegate to it. No `_IST`, no `+05:30` math, no `datetime.utcnow()`/bare `datetime.now()`. `Asia/Kolkata` is config/default only.
- **Tenant reads:** `scope_select(stmt, Model)` for queries and `guard_fetch_or_none()` for PK fetches on any model with `institution_id`. Baseline of `scripts/audit_tenant_isolation.py --check-baseline` stays empty.
- **Lifecycle:** `assert_tenant_live(tenant_id)` on API-token, WebSocket, device and background-job paths; HTTP routes use `authorize()`. Suspended/exiting/archived tenants are denied.
- **Migrations:** `python -m alembic heads` must print exactly one revision; join competing branches with a no-op merge revision.

See `AGENTS.md` for the full rules and `docs/infrastructure/SCHOOL_MAIN_CUTOVER_RUNBOOK.md` for promotion steps.

## Database Migrations

- Create migrations locally: `alembic revision --autogenerate -m "..."`
- Test against the LOCAL dev DB (`dev-up.sh --migrate`)
- Production upgrade is a deliberate manual step after deploy:
  `docker exec intelliattend-api-prod alembic upgrade head`
