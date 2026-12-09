# The row-level-security cutover

Row-level security is the backstop under the application layer. The
application scopes its queries by campus; RLS makes the *database* refuse a
row from another campus even if a query forgets.

This document is the runbook for switching the backstop on.

## What has to be true

1. A **policy** on every tenant-owned table, filtering on the campus.
2. **Row-level security enabled** on those tables — `CREATE POLICY` does not
   do this; only `ALTER TABLE … ENABLE ROW LEVEL SECURITY` does.
3. **FORCE** on those tables — otherwise the table owner bypasses the policy,
   and the owner is exactly who the application connects as today.
4. A **runtime role** that is neither the owner nor a superuser and cannot
   bypass RLS, with the privileges the application needs.
5. The application sets `app.current_institution_id` on **every** transaction.

All five are in `backend/alembic/versions/0066_rls_tenant_policies.py` and
`backend/app/core/tenant_session.py`.

## Rehearse it

The rehearsal applies the migration to a development database and then proves
the isolation from the runtime role's side:

```bash
cd backend
python scripts/rehearse_rls_cutover.py \
  --dsn postgresql://postgres:postgres@localhost:5432/intelliattend_dev \
  --bootstrap-dev-schema \
  --run-tests
```

* `--bootstrap-dev-schema` creates the schema from the ORM and stamps it just
  before the policy migration, so the rehearsal applies exactly that
  migration. **Development only** — in production the schema already exists.
* `--run-tests` also runs the row-level-security tests against that database.
* `--dry-run` reports what is wrong without changing anything.
* `--allow-non-dev` runs against a database whose name does not look like a
  development one. Use it deliberately.

It prints one line per step and a verdict. It exits non-zero if anything is
wrong, so it is safe to use as a gate.

### Running it in CI

The `rls-cutover` job does exactly this against a `postgres:16` service.

## What the rehearsal proves

* The policy is on every tenant-owned table, with row-level security
  **enabled** and **forced**, and the old login gate is gone.
* The runtime role is not a superuser, cannot bypass RLS, owns no table, and
  has the privileges the application needs.
* As the runtime role: a campus sees its **own** rows, another campus's rows
  are **invisible**, and a request with no campus on it sees **nothing**.
* The platform exemption is explicit: with `app.current_platform` set, the
  runtime role sees every campus; without it, it does not.

## The order matters

`0066` must be applied **before** the application stops connecting as the
table owner. Until it is applied, the old `role_scoped_access` login gate is
live, and that gate reads *"if you are logged in, you may see every row"*.

The application deliberately leaves `app.current_user_role` **unset** so that
the old gate stays closed while the migration is pending. See
`backend/app/core/tenant_session.py`.

## The production cutover

Do not start without a deploy window and approval.

1. Take a backup. Know how to restore it.
2. Stop the API container.
3. `alembic upgrade head` as the owner.
4. **Verify — change nothing.** This is the rehearsal of the rehearsal: it
   does not migrate, and it does not alter the role or its grants. It only
   reads the policies, checks the runtime role's attributes, and proves the
   isolation by reading *as* that role.

   ```bash
   python scripts/rehearse_rls_cutover.py \
     --dsn "$DATABASE_URL" --skip-migrate --verify-only --allow-non-dev
   ```

   It must print `VERDICT: the cutover is safe on this database.` If it
   cannot assume the runtime role, it tells you the exact grant to apply.

5. Point the application at `intelliattend_app` and start it.
6. Check `/api/v1/health/db` and a board heartbeat.
7. Watch the error rate for the first hour.

The verification in step 4 is read-only by construction: it does not
create or alter the role, does not change the grants, and does not migrate.
