# Production readiness

This document is the go/no-go checklist. The system is feature-complete for
the control plane; the items below must be verified before the words
"production-ready" are used.

## Required configuration (production `.env`)

| Variable | Why |
|---|---|
| `FIREBASE_PROJECT_ID`, `GOOGLE_APPLICATION_CREDENTIALS` | Real Firebase Auth; local work used the emulator at `127.0.0.1:9099`. |
| `FIREBASE_WEB_API_KEY` | Identity Toolkit REST calls verify generated one-time credentials. |
| `TENANT_BASE_DOMAIN` | Public tenant URLs: `<slug>.<base>`. |
| `ALLOWED_TENANT_HOST_SUFFIXES` | Hosts accepted for slug resolution. Registered `institution_domains` always work. |
| `PLATFORM_REQUIRE_MFA=true` | Enforces second factor on every platform identity. |
| `CORS_ORIGINS` | Explicit production origins; `*` is refused in production. |
| SMTP settings | Credential delivery. Currently credentials are shown once in the UI and copied manually. |
| `REDIS_ENABLED=true`, `REDIS_URL` | Background jobs and hydration cache. Local logs show Redis disabled. |

## Go / no-go checklist

1. **RLS cutover**: run the CI `rls-cutover` job against real PostgreSQL as the
   non-owner `intelliattend_app` role, plus a cross-tenant leak suite. Platform
   bypass is via `app.current_platform='true'`.
2. **Firebase**: real project, Web API key, and MFA enrolment for every
   `platform_admins` row. `POST /api/v1/platform/me/mfa/enroll` records the
   outcome of the provider-verified second factor.
3. **Tests**: full suite on PostgreSQL (`INTELLIATTEND_TEST_POSTGRES=1`),
   integration tests with `--run-integration`, and the frontend `npm run test`.
   SQLite missed a real `timestamptz` bug, so Postgres execution is mandatory.
4. **Backup / restore drill** (below): verify a restore into a clean database.
5. **Migration rollback**: one-step `0083 → 0082 → 0083` is verified locally.
   A full-chain downgrade to base is **not** currently viable: legacy
   merge/branch migrations and dependent objects (e.g. `syllabus_units`) stop it
   around `0022`. This is recorded as migration debt, not used as a rollback
   strategy. For a fresh environment use the bootstrap above; for a release
   rollback use the one-step migration downgrade.
6. **Exit / retention**: `exit_gate` checks a 90-day default retention, but an
   actual purge has not been implemented or rehearsed.
7. **Edge hardening**: confirm the wildcard TLS/Caddy and domain allowlist at the
   edge; slug fallback alone must not accept arbitrary Host headers.
8. **Monitoring**: alert on outbox and media-push scheduler failures, which were
   observed locally as "No tenant context" and Redis connection errors.
9. **Audit**: platform reads now write `PLATFORM_READ` events; confirm log
   shipping and immutability for both audit tables.
10. **Deployment policy**: staging is triggered on push to `school-dev` **and**
    manual dispatch in the workflow. AGENTS.md must say the same thing.

## Empty database bootstrap (important)

`0001_baseline.py` is a no-op that assumes an existing schema. An empty database
therefore **cannot** reach head with `alembic upgrade head` alone. Use the
committed structure-only snapshot first:

```bash
export DATABASE_URL='postgresql+asyncpg://user:pass@host:5432/intelliattend_dev'
python backend/scripts/bootstrap_empty_db.py
```

The script refuses non-dev database names unless `--allow-non-dev` is passed,
loads `backend/schema/bootstrap.sql` (structure only, no data or secrets), stamps
head and verifies `alembic upgrade head`. Verified locally: empty DB → head, then
`downgrade 0082` → `upgrade head` cleanly.

## Backup and restore drill

```bash
# Backup (from the app host, never from a developer laptop)
pg_dump -Fc -h "$DB_HOST" -p 5432 -U "$DB_USER" "$DB_NAME" > backup_$(date +%F).dump

# Restore into a clean database, then verify row counts and RLS policies
createdb -h "$DB_HOST" -U "$DB_USER" intelliattend_restore_drill
pg_restore -h "$DB_HOST" -U "$DB_USER" -d intelliattend_restore_drill backup_$(date +%F).dump
psql -h "$DB_HOST" -U "$DB_USER" -d intelliattend_restore_drill \
  -c "SELECT count(*) FROM institutions; SELECT count(*) FROM users;"
```

Acceptance: restore completes without errors, row counts match, and a
cross-tenant query as `app_rw` returns zero rows.

## Known non-blockers

- Subscription is a curated configuration bundle, not billing/invoices.
- No nested groups; group capability switches are per role, not per group.
- API tokens have no rotation or IP allowlist (`last_used_at` is recorded).
- Frontend has no component/visual regression tests; it now has unit tests for
  the axis resolver.

## Promotion status (2026-11-29)

- Release PR #167 (`school-dev` -> `school-main`) merged; production CI green.
- Hotfixes pushed to `school-main` and backported to `school-dev` via PR #169:
  migration index-column fix, superuser-safe RLS role setup, and RLS-safe
  pre-deploy backup through the peer-auth postgres socket.
- Production DB role `intelliattend_app` created out of band with admin option
  granted to `intelliattend`; migration chain is being applied manually after
  deploy succeeds.
- Deploy was moved into `ci.yml` as its final job (`needs:` on the heavy
  gates). `deploy-do.yml` is manual-only now. This removes the `workflow_run`
  trap where reruns reused a stale workflow definition from the original run.
