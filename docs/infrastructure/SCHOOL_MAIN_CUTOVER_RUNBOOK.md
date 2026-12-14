# `school-main` cutover runbook

Use this for the promotion that includes migration `0118_submitted_at_timestamptz`
and the Alembic merge revision `3c722ea4859f`. Never push directly to
`school-main`; open a PR from `school-dev` only after every gate below is green.

## 0. Go / no-go preconditions

- [ ] PR `school-dev` → `school-main` created (no direct push).
- [ ] Full CI on `school-dev` green, including `Test`, `Lint`, `Security Gate`, `CodeQL`.
- [ ] `Deploy to Staging` green with `SMOKE RESULT: ALL GREEN`.
- [ ] 24-hour soak on `school-dev` with no 5xx spike and no `BOARD_CLOCK_DRIFT` anomaly.
- [ ] `python -m alembic heads` reports exactly **one** revision: `3c722ea4859f (head)`.

## 1. Rehearse on a clone first (never on live data)

Create a fresh database and let the bootstrap script stamp head, then walk the
migration down and up with a lock timeout:

```bash
export DATABASE_URL='postgresql+asyncpg://<user>:<pw>@<host>:5433/intelliattend_rollback_drill'
cd backend
python scripts/bootstrap_empty_db.py
python -m alembic downgrade 0117_platform_audit_immutability
```

Seed a known UTC `submitted_at`, then time the rewrite:

```bash
PGOPTIONS="-c lock_timeout=5000" python -m alembic upgrade head
```

Rehearsal baseline from the 2026-12-05 drill: **1.915 s**, `submitted_at`
`timestamp without time zone` → `timestamp with time zone`, value preserved as
`13:11:58+00:00` (no +5:30 shift). Roll back and re-upgrade to prove reversibility:

```bash
python -m alembic downgrade ca61a44890bd
python -m alembic downgrade 0117_platform_audit_immutability
python -m alembic upgrade head
```

> On the merged head, `downgrade 0117_platform_audit_immutability` lands on
> `ca61a44890bd` (the merge revision's other parent) first. Step through both
> revisions as shown. Do **not** replay migrations onto a schema that was
> created from `schema/bootstrap.sql` and only stamped: `0095_board_profile_section`
> will try to add a column the snapshot already contains. Use a fresh baseline.

## 2. Verify the runtime database role

The application must connect as a non-owner, `NOBYPASSRLS` role. Run as a DBA:

```sql
SELECT rolname, rolsuper, rolbypassrls
FROM pg_roles WHERE rolname = 'intelliattend_app';
-- expected: intelliattend_app | f | f

SELECT count(*)
FROM pg_class c JOIN pg_roles r ON r.oid = c.relowner
WHERE r.rolname = 'intelliattend_app' AND c.relkind IN ('r','p');
-- expected: 0

SELECT count(*) FROM pg_class
WHERE relkind IN ('r','p') AND relrowsecurity AND relforcerowsecurity;
-- expected: every tenant table (154 in the Dec 2026 dev schema)
```

`app/core/database.py::assert_runtime_db_role()` also fails closed in production
if the DSN username is not `intelliattend_app`. Do not disable it.

## 3. Production upgrade

After the image deploy succeeds:

```bash
docker exec intelliattend-api-prod env \
  PGOPTIONS="-c lock_timeout=5000" \
  alembic upgrade head
```

- `lock_timeout=5000` fails fast instead of blocking writers indefinitely.
- Verify `alembic current` equals `3c722ea4859f`.
- Spot-check `submitted_at` type on `attendance_sessions` and 5 pre-cutover rows;
  values must be the original UTC instants.
- Run the tenant ZIP export smoke as `intelliattend_app` and confirm
  `manifest.json` digests, `platform_audit_events` absent, zero cross-tenant rows.

## 4. Rollback

If the cutover must be reversed:

```bash
docker exec intelliattend-api-prod env \
  PGOPTIONS="-c lock_timeout=5000" \
  alembic downgrade ca61a44890bd
docker exec intelliattend-api-prod env \
  PGOPTIONS="-c lock_timeout=5000" \
  alembic downgrade 0117_platform_audit_immutability
```

`0118.downgrade()` converts `submitted_at` back with `AT TIME ZONE 'UTC'`,
preserving the instant. Verify row counts and the 5 spot-check rows before
declaring the rollback complete. Never delete audit or financial rows.

## 5. References

- Foundation commit set: `c075d313`, `bbd510a9`, `f18ed8a1`, `68261b7a`, `85475bd5`
- Edge Case #4: `fcd40692`, `a102d1fc`, `3efe8ec7` (+ merge `cc85c30d`)
- CI/smoke fixes: `822d907c`, `68df1013`
- Architecture: `backend/docs/adr/ADR-006-TIMEKERNEL-AND-RLS-EXPORT.md`
