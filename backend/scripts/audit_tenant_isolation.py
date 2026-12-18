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
            # Check the CLASS BODY, not the whole file. A docstring that says
            # "this table deliberately has no institution_id" must not mark
            # the class as tenant-owned (platform_admins was a false positive).
            class_src = ast.unparse(node)
            if any("Base" in b for b in bases) and "institution_id" in class_src:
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

# Paths whose reads are deliberately not campus-scoped, so the audit does
# not report them as defects.
#
#   app/modules/platform/ - the platform console reads across tenants on
#     purpose; every such read is audited in platform_audit_events.
#   app/core/tenancy/     - this package IS the scoping machinery. Its own
#     queries are explicitly filtered on institution_id, or are the
#     deliberately cross-tenant ones.
#
# The audit also reads `scripts/` and `alembic/versions/`, because a
# consolidation script or a data migration can leak exactly as badly as a
# route can. Those two directories have their own category exemptions:
#
#   alembic/versions/ - a migration is a ONE-TIME, owner-run, cross-tenant
#     operation by definition. The migration that fixed every row's
#     timezone could not have been tenant-scoped and still have fixed
#     every row.
#   scripts/seed_     - development seed data. It creates demo rows for a
#     demo tenant, and it is not part of a deployment.
#
# Everything else in scripts/ is audited, so a NEW operational script is
# covered by default rather than by remembering to add an exemption.
EXEMPT_PREFIXES = (
    "app/modules/platform/",
    "app/core/tenancy/",
    "alembic/versions/",
    "scripts/seed_",
    # A codemod that ADDS scope_select; its selects are templates, not reads.
    "scripts/apply_scope_select",
    # Validates the time model across every tenant, by design.
    "scripts/validate_time_model",
    # A platform admin has no institution, so there is no campus to scope to.
    "scripts/create_platform_admin",
    "scripts/ensure_admin",
    # Audits the board fleet across tenants, by design.
    "scripts/audit_board_firebase",
    # Merges one tenant into another - cross-tenant by definition.
    "scripts/consolidate_tenant",
    # One-time Phase 2 backfill: runs under system_context (the platform RLS
    # exemption) and must read every tenant's papers to group them. It is an
    # operator-run script, never a request path.
    "scripts/backfill_exam_paper_candidates",
    # Development data inspection and import.
    "scripts/analyze_excel",
    "scripts/sync_excel_to_db",
    # Local development stack and server.
    "scripts/dev_stack",
    "scripts/run_dev_api",
    # Route inventory - reads no rows.
    "scripts/inventory_routes",
)

# A line carrying this marker is a reviewed, deliberate exception.
EXEMPTION_MARKER = "audit-exempt:"


def _parent_map(tree: ast.AST) -> dict[int, ast.AST]:
    parents: dict[int, ast.AST] = {}
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            parents[id(child)] = node
    return parents


def _enclosing_statement(parents: dict[int, ast.AST], node: ast.AST) -> ast.AST | None:
    """The whole expression the raw SQL fragment belongs to.

    A SQLAlchemy query is a chain - ``select(...).select_from(...).where(...)``
    - and the ``select()`` call is at the *bottom* of it. So the fragment is
    walked up to the top of the chain, and the top of the chain is what
    decides whether the query is scoped.
    """
    current = node
    while True:
        parent = parents.get(id(current))
        if parent is None:
            break
        if isinstance(parent, ast.keyword):
            current = parent
            continue
        if isinstance(parent, ast.Attribute):
            # `select(...).select_from(...)` - the Attribute is the link
            # between the chain and the call that uses it.
            current = parent
            continue
        if isinstance(parent, ast.Call) and isinstance(parent.func, ast.Attribute):
            current = parent
            continue
        break
    return current


def _line_has_exemption(path: pathlib.Path, node: ast.Call) -> bool:
    """Is there a reviewed exemption marker on this statement?"""
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        return False
    start = node.lineno - 1
    end = min(node.end_lineno or node.lineno, len(lines))
    for line in lines[start:end]:
        if EXEMPTION_MARKER in line:
            return True
    return False


# Roots the audit reads.
#
# `app/` is the product. The operational scripts and the migrations touch
# the same tables and can leak just as easily: a consolidation script that
# updates one tenant's rows without a filter is the same defect as a
# route that does. Those directories were outside the scan, so a leak
# there was invisible.
AUDIT_ROOTS = (ROOT, BACKEND / "scripts", BACKEND / "alembic" / "versions")

for audit_root in AUDIT_ROOTS:
  for f in audit_root.rglob("*.py"):
    if f.parent.name == "models":
        continue
    rel = f.relative_to(BACKEND).as_posix()
    if any(rel.startswith(p) for p in EXEMPT_PREFIXES):
        continue
    # utf-8-sig so a file saved with a byte-order mark still parses.
    src = f.read_text(encoding="utf-8-sig")
    try:
        tree = ast.parse(src)
    except SyntaxError as exc:
        # A file the audit cannot read is a file the audit cannot vouch for.
        # Skipping it silently would make the gate meaningless.
        unparsed.append(f"{f.relative_to(BACKEND).as_posix()} (line {exc.lineno})")
        continue

    # A select() that is the statement argument of a scope_select() call is
    # already campus-scoped. This has to be found structurally: comparing
    # the selected columns against the scope_select arguments misses
    # `scope_select(select(User.id, User.name), User)`, because the columns
    # are not the model.
    scoped_selects: set[int] = set()
    scoped_models: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and ast.unparse(node.func).endswith("scope_select"):
            for arg in node.args[:1]:
                for child in ast.walk(arg):
                    if isinstance(child, ast.Call) and ast.unparse(child.func) == "select":
                        scoped_selects.add(id(child))
            for arg in node.args[1:]:
                scoped_models.add(ast.unparse(arg))
            for kw in node.keywords:
                scoped_models.add(ast.unparse(kw.value))

    parents = _parent_map(tree)

    # a primary-key fetch wrapped in guard_fetch_or_none is already tenant
    # safe - the guard returns None for a row owned by another tenant
    guarded_pks: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and ast.unparse(node.func).endswith("guard_fetch_or_none"):
            for child in ast.walk(node):
                guarded_pks.add(id(child))

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = ast.unparse(node.func)

        if func == "select":
            if id(node) in scoped_selects:
                # Already wrapped in scope_select - the campus filter is on it.
                continue
            if _line_has_exemption(f, node):
                # A reviewed, deliberate exception. The marker is honoured
                # here exactly as it is for raw SQL: without it, a query that
                # is scoped by an explicit institution_id argument - a
                # tenant being created, a grant run by the platform console -
                # could only be expressed by dropping the filter, which is
                # worse than saying so in a comment.
                continue
            # A statement that filters on institution_id is scoped. This is
            # the same judgement the raw-SQL branch makes, and it was
            # missing here, so the two halves of the audit disagreed about
            # what "scoped" means.
            #
            # The limitation is deliberate and known: the audit can see that
            # a query names institution_id, not that it names the RIGHT one.
            # That is what the ratchet and code review are for.
            statement = _enclosing_statement(parents, node)
            if statement is not None and "institution_id" in ast.unparse(statement).lower():
                continue
            for arg in node.args:
                name = ast.unparse(arg).split(".")[0]
                if name in tenant_owned and ast.unparse(arg) not in scoped_models:
                    unscoped_select.append(
                        (f.relative_to(BACKEND).as_posix(), node.lineno, ast.unparse(arg))
                    )

        if func.endswith(".get") and len(node.args) >= 1:
            if _line_has_exemption(f, node):
                continue
            name = ast.unparse(node.args[0]).split(".")[0]
            if name in tenant_owned and id(node) not in guarded_pks:
                pk_fetches.append(
                    (f.relative_to(BACKEND).as_posix(), node.lineno, ast.unparse(node.args[0]))
                )

        if func == "text":
            sql = ast.unparse(node.args[0]).lower() if node.args else ""
            if "institution_id" in sql:
                # The statement filters on the campus itself, so it is
                # scoped. Raw SQL cannot be rewritten automatically, so it
                # has to say so in the statement.
                continue
            # The fragment may be one piece of a statement that is scoped
            # elsewhere - `enrollments.status = 'active'` beside
            # `enrollments.institution_id = :campus`. Look at the whole
            # statement before reporting.
            statement = _enclosing_statement(parents, node)
            if statement is not None and "institution_id" in ast.unparse(statement).lower():
                continue
            # An explicit, reviewed exemption on the line.
            if _line_has_exemption(f, node):
                continue
            for table in table_names:
                if table.lower() in sql:
                    raw_sql.append((f.relative_to(BACKEND).as_posix(), node.lineno, table))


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
        print(
            "::error::create it once with: python scripts/audit_tenant_isolation.py --write-baseline"
        )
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
