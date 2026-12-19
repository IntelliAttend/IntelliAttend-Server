#!/usr/bin/env python
"""Audit business code for clocks that bypass the tenant time authority.

Forbidden in business modules:
  * tenant_now()      - naive server-local clock (use app.core.time.now())
  * tenant_today()        - server-local date (use app.core.time.today())
  * datetime.utcnow()   - deprecated and naive (use app.core.time.utc_now())
  * fixed +05:30 / Asia/Kolkata literals outside the authority files

``datetime.now(UTC)`` is allowed: instants are stored in UTC. The rule is
about *tenant-local* time, which must come from ``app.core.time`` through
``institutions.timezone``.

Run from ``backend/``:

    python scripts/audit_time_clocks.py                 # report
    python scripts/audit_time_clocks.py --write-baseline
    python scripts/audit_time_clocks.py --check-baseline  # CI gate

The baseline works like the tenant-isolation baseline: existing findings
are known debt, and a NEW one fails the build. Fix the call site, do not
add it to the baseline.
"""

from __future__ import annotations

import json
import pathlib
import re
import sys

from app.core.time import today as tenant_today

from app.core.time import now as tenant_now

BACKEND = pathlib.Path(__file__).resolve().parent.parent
ROOT = BACKEND / "app"
BASELINE = pathlib.Path(__file__).with_name("time_clocks_baseline.json")

# Business code only. Models (ORM defaults), alembic migrations, seed scripts
# and tests are not request-path business logic.
SCOPED = ("api", "modules", "services", "repositories", "core", "utils")

# These files DEFINE the authority or the platform default. They are allowed
# to mention the default timezone; every other module is not.
AUTHORITY = {
    "app/core/time.py",
    "app/core/config.py",
    "app/core/tenancy/context.py",
}

PATTERNS = {
    "bare_datetime_now": re.compile(r"\bdatetime\.now\(\s*\)"),
    "date_today": re.compile(r"\bdate\.today\(\s*\)"),
    "utcnow": re.compile(r"\bdatetime\.utcnow\("),
    "fixed_timezone": re.compile(r"\+05:30|Asia/Kolkata"),
}

findings: dict[str, list[tuple[str, int, str]]] = {key: [] for key in PATTERNS}
unparsed: list[str] = []

for sub in SCOPED:
    directory = ROOT / sub
    if not directory.exists():
        continue
    for path in directory.rglob("*.py"):
        rel = path.relative_to(BACKEND).as_posix()
        if rel in AUTHORITY:
            continue
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeError):
            unparsed.append(rel)
            continue
        for number, line in enumerate(lines, 1):
            stripped = line.strip()
            if stripped.startswith("#"):
                continue
            for kind, pattern in PATTERNS.items():
                if pattern.search(line):
                    findings[kind].append((rel, number, stripped[:120]))

total = 0
for kind, rows in findings.items():
    print(f"\n=== {kind}: {len(rows)} ===")
    for rel, number, code in rows:
        print(f"  {rel}:{number}: {code}")
    total += len(rows)
print(f"\nTOTAL: {total}")


def fingerprint(rows: list[tuple[str, int, str]]) -> list[str]:
    """Identity independent of line numbers, so unrelated edits do not churn."""
    return sorted(f"{path}::{code}" for path, _, code in rows)


report = {kind: fingerprint(rows) for kind, rows in findings.items()}

if "--write-baseline" in sys.argv:
    BASELINE.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"baseline written: {BASELINE}")
    sys.exit(0)

if "--check-baseline" in sys.argv:
    if not BASELINE.exists():
        print(f"::error::no baseline at {BASELINE}")
        print("::error::create it once with: python scripts/audit_time_clocks.py --write-baseline")
        sys.exit(1)
    baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
    regressions = 0
    for kind, current in report.items():
        known = set(baseline.get(kind, []))
        new = [item for item in current if item not in known]
        if new:
            regressions += len(new)
            print(f"::error::{kind}: {len(new)} new finding(s) not in the baseline")
            for item in new[:20]:
                print(f"::error::  {item}")
    if unparsed:
        regressions += len(unparsed)
        print(f"::error::{len(unparsed)} file(s) could not be read, so they were not audited")
    if regressions:
        print(
            f"\nTIME CLOCK REGRESSION: {regressions} new finding(s). "
            "Use app.core.time.now() / today() / utc_now() instead."
        )
        sys.exit(1)
    print("time clocks: no new findings beyond the baseline")
    sys.exit(0)
