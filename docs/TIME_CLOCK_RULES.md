# Time clock rules — Server

Tenant-local time has one authority: `app/core/time.py`. It resolves
`institutions.timezone` through the request's `TenantContext`, and falls back
to `settings.TIMEZONE` for background work.

## The rule

Business code (`app/api`, `app/modules`, `app/services`, `app/repositories`,
`app/core`, `app/utils`) must not use:

```python
datetime.now()        # naive server-local clock
date.today()          # server-local date
datetime.utcnow()     # deprecated, naive
+05:30                 # fixed offset
Asia/Kolkata           # hardcoded tenant timezone
```

`datetime.now(UTC)` is allowed — instants are stored in UTC. The invariant is
about *tenant-local* time.

## Use this instead

```python
from app.core import time as time_mod

now_local = time_mod.now()      # tenant-local, tz-aware
today = time_mod.today()        # tenant-local date
instant = time_mod.utc_now()    # UTC instant for storage
```

For a background job that belongs to one institution, set the tenant context
first (`set_tenant_context`), then call the same functions.

## Enforcement

`backend/scripts/audit_time_clocks.py --check-baseline` runs in CI on every PR
and `school-dev` push. It uses a baseline: 19 legacy call sites are recorded in
`backend/scripts/time_clocks_baseline.json`. The number may not go up.

```bash
cd backend
python scripts/audit_time_clocks.py                 # report
python scripts/audit_time_clocks.py --check-baseline  # gate
python scripts/audit_time_clocks.py --write-baseline  # ONLY when deliberately reducing debt
```

Do not re-baseline to silence a new finding. Fix the call site.

## Related

`TODO.md` §A (Clock & units), `docs/architecture/CONTEXT.md` §3.4, and
`app/core/timekernel/` on `feature/time-calendar-kernel` (the richer engine
that will eventually own this authority).
