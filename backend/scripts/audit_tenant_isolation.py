#!/usr/bin/env python
"""Audit the tenant boundary.

Finds three ways a tenant-owned row can be read without the tenant filter:

  1. ``select(Model)`` not wrapped in ``scope_select``
  2. ``session.get(Model, pk)`` - a primary-key fetch bypasses every filter
  3. raw SQL naming a tenant-owned table

Run it from ``backend/``:

    python scripts/audit_tenant_isolation.py

The point is that a new unscoped read should fail the build rather than be
found in production.

Scope is the application layer. The database-level backstop (row-level
security) is a separate matter - see docs/architecture/MULTITENANCY.md.
"""

import ast
import json
import pathlib
import sys

# Resolved from this file's own location so the script runs the same way on
# a developer laptop and on a CI runner.
BACKEND = pathlib.Path(__file__).resolve().parent.parent
MODELS = BACKEND / "app" / "models"
ROOT = BACKEND / "app"
BASELINE = pathlib.Path(__file__).with_name("tenant_isolation_baseline.json")

tenant_owned: set[str] = set()
table_names: dict[str, str] = {}
for f in MODELS.glob("*.py"):
    src = f.read_text(encoding="utf-8")
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            bases = {ast.unparse(b) for b in node.bases}
            if any("Base" in b for b in bases) and "institution_id" in src:
                tenant_owned.add(node.name)
                for stmt in node.body:
                    if isinstance(stmt, ast.Assign):
                        for tgt in stmt.targets:
                            if (
                                isinstance(tgt, ast.Name)
                                and tgt.id == "__tablename__"
                                and isinstance(stmt.value, ast.Constant)
                            ):
                                table_names[stmt.value.value] = node.name

print(f"tenant-owned models: {len(tenant_owned)}")
print(f"tenant-owned tables: {len(table_names)}")

unscoped_select: list[tuple[str, int, str]] = []
pk_fetches: list[tuple[str, int, str]] = []
raw_sql: list[tuple[str, int, str]] = []
unparsed: list[str] = []

for f in ROOT.rglob("*.py"):
    if f.parent.name == "models":
        continue
    # utf-8-sig so a file saved with a byte-order mark still parses.
    src = f.read_text(encoding="utf-8-sig")
    try:
        tree = ast.parse(src)
    except SyntaxError as exc:
        # A file the audit cannot read is a file the audit cannot vouch for.
        # Skipping it silently would make the gate meaningless.
        unparsed.append(f"{f.relative_to(ROOT).as_posix()} (line {exc.lineno})")
        continue

    scoped_models: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and ast.unparse(node.func).endswith("scope_select"):
            for arg in node.args:
                scoped_models.add(ast.unparse(arg))
            for kw in node.keywords:
                scoped_models.add(ast.unparse(kw.value))

    # a primary-key fetch wrapped in guard_fetch_or_none is already tenant
    # safe - the guard returns None for a row owned by another tenant
    guarded_pks: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and ast.unparse(node.func).endswith(
            "guard_fetch_or_none"
        ):
            for child in ast.walk(node):
                guarded_pks.add(id(child))

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = ast.unparse(node.func)

        if func == "select":
            for arg in node.args:
                name = ast.unparse(arg).split(".")[0]
                if name in tenant_owned and ast.unparse(arg) not in scoped_models:
                    unscoped_select.append(
                        (f.relative_to(ROOT).as_posix(), node.lineno, ast.unparse(arg))
                    )

        if func.endswith(".get") and len(node.args) >= 1:
            name = ast.unparse(node.args[0]).split(".")[0]
            if name in tenant_owned and id(node) not in guarded_pks:
                pk_fetches.append(
                    (f.relative_to(ROOT).as_posix(), node.lineno, ast.unparse(node.args[0]))
                )

        if func == "text":
            sql = ast.unparse(node.args[0]).lower() if node.args else ""
            for table in table_names:
                if table.lower() in sql:
                    raw_sql.append((f.relative_to(ROOT).as_posix(), node.lineno, table))


def report(title: str, rows: list[tuple[str, int, str]]) -> None:
    print(f"\n=== {title}: {len(rows)} ===")
    by_file: dict[str, list[tuple[int, str]]] = {}
    for path, line, model in rows:
        by_file.setdefault(path, []).append((line, model))
    for path in sorted(by_file):
        print(f"  {path}")
        for line, model in sorted(by_file[path])[:6]:
            print(f"     {line}: {model}")


def fingerprint(rows: list[tuple[str, int, str]]) -> list[str]:
    """Stable identity of a finding, independent of line numbers.

    Line numbers move whenever an unrelated line is added above, so the
    baseline compares *what* was found, not *where*.
    """
    # as_posix() so the fingerprint is identical on Windows and Linux:
    # a backslash separator would make every finding look new to CI.
    return sorted(f"{path}::{model}" for path, _, model in rows)


report("UNSCOPED select() on tenant-owned models", unscoped_select)
report("PRIMARY-KEY fetch (bypasses every tenant filter)", pk_fetches)
report("RAW SQL naming a tenant-owned table", raw_sql)

total = len(unscoped_select) + len(pk_fetches) + len(raw_sql)
print(f"\nTOTAL: {total}")

findings = {
    "unscoped_select": fingerprint(unscoped_select),
    "pk_fetches": fingerprint(pk_fetches),
    "raw_sql": fingerprint(raw_sql),
}

if unparsed:
    print(f"\n=== FILES THE AUDIT COULD NOT READ: {len(unparsed)} ===")
    for path in unparsed:
        print(f"  {path}")
    print("  (a file that does not parse cannot be audited - fix it before trusting this report)")

if "--write-baseline" in sys.argv:
    BASELINE.write_text(json.dumps(findings, indent=2) + "\n", encoding="utf-8")
    print(f"baseline written: {BASELINE}")
    sys.exit(0)

if "--check-baseline" in sys.argv:
    if not BASELINE.exists():
        print(f"::error::no baseline at {BASELINE}")
        print("::error::create it once with: python scripts/audit_tenant_isolation.py --write-baseline")
        sys.exit(1)
    baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
    regressions = 0
    for kind, current in findings.items():
        known = set(baseline.get(kind, []))
        new = [item for item in current if item not in known]
        if new:
            regressions += len(new)
            print(f"::error::{kind}: {len(new)} new finding(s) not in the baseline")
            for item in new[:20]:
                print(f"::error::  {item}")
    if unparsed:
        regressions += len(unparsed)
        print(f"::error::{len(unparsed)} file(s) could not be parsed, so they were not audited")
        for path in unparsed[:20]:
            print(f"::error::  {path}")
    if regressions:
        print(
            f"\nTENANT ISOLATION REGRESSION: {regressions} new finding(s). "
            "Scope the query (scope_select), guard the fetch (guard_fetch_or_none), "
            "or namespace the Redis key (tenant_key)."
        )
        sys.exit(1)
    print("tenant isolation: no new findings beyond the baseline")
    sys.exit(0)
