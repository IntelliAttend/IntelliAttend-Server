# ADR-006: TimeKernel and dynamic RLS-protected tenant export

> **Date:** 2026-12-05
> **Status:** Accepted
> **Deciders:** Platform engineering

## Context

SmartBoards, exams and timetables were making time decisions from several
sources: fixed `+05:30` offsets, naive/aware comparisons, inclusive window
queries with no tie-break, and client-supplied epochs. Tenant offboarding had
a manifest-only "export" that listed row counts but never produced the data,
and off-service tenants still had WebSocket, API-token and background-job
paths open.

## Decision

**One clock.** `app.core.time.utc_now()` is the only "now"; `Clock`,
`context_clock()` and the test freezer delegate to it. Local→UTC conversion is
DST-safe (`fold`/nonexistent handling). No operational fixed-offset math.

**One window gate.** `SessionWindowResolver` is the only live-window decision.
Period and exam selection is strictly half-open `[start, end)` with
`ORDER BY start_time, id`. Closed-session grace is a named policy scoped to a
session id, never used to guess the running period. Exams additionally require
an active `academic_term` and a teaching day from `CalendarEngine`.

**Immutable replay.** Attendance writes use `ON CONFLICT DO NOTHING` with
`RETURNING`; an empty RETURNING result is idempotent success, and an existing
mark is never overwritten.

**Fail-closed lifecycle.** `assert_tenant_live(tenant_id)` gates API tokens,
auth verification, WebSockets/ticket redemption, bus devices, board
registration and operational jobs. `suspended`/`exiting`/`archived` tenants are
denied; pre-live tenants may still configure themselves.

**Dynamic RLS export.** Tenant tables are discovered from `pg_class` as
FORCE-RLS tables with `institution_id` (no hardcoded list; `platform_audit_events`
excluded). Reads run in a tenant-scoped session with
`set_config('app.current_platform','false',true)`. The result streams as a ZIP
of `manifest.json` (counts + SHA-256) and per-table JSONL via
`SpooledTemporaryFile`, so memory stays bounded. `TENANT_EXPORTED` is audited in
platform context in its own transaction.

## Consequences

### Positive

- Back-to-back periods/exams cannot double-match; DST gaps and folds are explicit.
- New tenant tables are exported automatically; cross-tenant leakage is
  structurally impossible under `NOBYPASSRLS`.
- Suspension blocks every operational door, not just Firebase HTTP.

### Negative / risks

- `ALTER COLUMN ... TYPE timestamptz` in `0118` rewrites `attendance_sessions`
  under `ACCESS EXCLUSIVE` lock; rehearse with `lock_timeout=5000` (measured
  1.915 s on the clone).
- ZIP spooling needs `/tmp` headroom ≥ 3× the largest archive.
- The old dev DB built from a bootstrap snapshot cannot be walked through the
  merged school-dev branch; use a fresh baseline for migration drills.

## Alternatives considered

| Option | Why not |
|---|---|
| Inclusive exam windows with `[0]` pick | Nondeterministic at exact boundaries — exam-integrity risk |
| Hardcoded table list for export | Goes stale as new FORCE-RLS tables are added |
| Single `.xlsx` export | 121+ tabs exhausts RAM and corrupts typed IDs/timestamps |
| Rebase the feature branch onto `school-dev` | Replays 44 commits and risks cascading conflict loss; used a forward merge |

## Verification

Full SQLite and PG-mode suites green in one process; PG tests run as
`intelliattend_app` (`rolsuper=false`, `rolbypassrls=false`, owns 0 tables).
Two-tenant runtime test proves zero cross-tenant rows and suspended-A lockout
while B stays live. Real-scale export: 82,166 rows, 3.42 MB, 10.4 MB RSS delta,
153 matching digests. Staging smoke `ALL GREEN`.

## References

- `app/core/time.py`, `app/core/timekernel/`, `app/core/tenancy/lifecycle_gate.py`
- `app/services/tenant_export_service.py`, `app/modules/platform/lifecycle.py`
- `tests/architecture/test_timekernel_invariants.py`,
  `tests/workflow/test_tenant_export_isolation_pg.py`
- `docs/infrastructure/SCHOOL_MAIN_CUTOVER_RUNBOOK.md`
