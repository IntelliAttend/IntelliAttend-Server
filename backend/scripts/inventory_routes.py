#!/usr/bin/env python
"""Generate the multitenancy route inventory.

Every HTTP and WebSocket route in the app is listed with:

  * its business module (see docs/architecture/MULTITENANCY.md §4)
  * whether it is guarded by ``app.core.authorization.authorize()``, by some
    other dependency, or by nothing at all.

The output is the working checklist for the tenant-boundary audit: a route
that is neither ``authorize``-guarded nor explicitly listed as public/device
authenticated must be treated as a tenant-isolation risk until proven
otherwise.

Run from ``backend/``:

    python scripts/inventory_routes.py
    python scripts/inventory_routes.py --out ../docs/architecture/MULTITENANCY_ROUTE_INVENTORY.md
    python scripts/inventory_routes.py --summary

Importing ``main`` boots the app module graph (logging, observability) but
does not connect to the database, Redis or Firebase. Exit codes: 0 = report
written, 1 = an import/runtime failure (report not produced).
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

from app.core.time import today as tenant_today

# Imported lazily inside main() so --help works without app dependencies.

AUTHORIZATION_FILE = "authorization.py"
# The router-level gate used by include_router(..., dependencies=[...]) is
# gated_route() from app/core/tenancy/context.py. It chains off authorize(),
# but the call the detector sees is context.py's inner ``_route``, so the
# detector has to recognise it as an authorize-equivalent.
TENANCY_CONTEXT_FILE = "tenancy" + "/" + "context.py"
GATED_ROUTE_NAMES = ("_route", "gated_route")

# Ordered (module, prefixes) rules. First match wins, so broad surfaces such
# as /api/v1/admin are matched before narrower board/system paths.
MODULE_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("auth", ("/api/v1/auth",)),
    ("public", ("/api/v1/public", "/public/")),
    ("admin_console", ("/api/v1/admin", "/api/v2/admin", "/api/v1/hod", "/api/v1/principal")),
    ("syllabus", ("/api/v2/syllabus",)),
    ("notifications", ("/api/v1/notifications", "/api/v1/whatsapp", "/api/v1/user/")),
    ("resources", ("/api/v1/resources", "/college-resources")),
    ("transport", ("/api/v1/transport",)),
    (
        "smartboard",
        (
            "/api/v1/board",
            "/api/v1/device",
            "/api/v1/websocket",
            "/api/v1/admin/board",
            "/board/",
            "/boards",
            "/hydrate",
            "/hydration",
            "/release",
            "/check-update",
            "/download",
            "/versions",
            "/upload-update",
            "/ci-upload",
            "/update-status",
            "/telemetry",
            "/heartbeat",
            "/current-state",
            "/active",
            "/sync/vault",
            "/config",
            "/pin",
            "/verify-session",
            "/status",
            "/logout",
            "/check-account",
            "/time",
        ),
    ),
    ("student", ("/api/v1/student", "/register/")),
    (
        "attendance_core",
        (
            "/api/v1/session",
            "/api/v1/start-session",
            "/api/v1/schedule",
            "/api/v1/faculty",
            "/api/v1/attendance",
            "/session/",
            "/sessions",
            "/attendance/",
            "/timetable",
            "/my-allocations",
            "/faculty/",
            "/start-session",
        ),
    ),
    (
        "system",
        (
            "/api/v1/health",
            "/api/v1/time",
            "/api/v2/system",
            "/api/v1/system",
            "/health",
            "/ws",
            "/metrics",
            "/preflight",
            "/ready",
            "/docs",
            "/redoc",
            "/openapi.json",
            "/",
        ),
    ),
]

MODULE_BLURB = {
    "attendance_core": "Sessions, timetable, marking, sections, faculty, students",
    "smartboard": "Board profiles, config, hydration, updates, WS, telemetry",
    "admin_console": "Admin/principal/HOD reporting and management surface",
    "transport": "Bus devices, trips, boardings, positions",
    "notifications": "Notification fan-out, preferences, WhatsApp mappings",
    "syllabus": "Curriculum, units, topic completion",
    "resources": "Faculty/student resource library",
    "student": "Student self-service and registration",
    "auth": "Token, registration, identity",
    "public": "Unauthenticated public assets",
    "system": "Health, docs, operational endpoints",
    "unclassified": "No module rule matched — must be fixed before merge",
}


def load_app():
    """Import the FastAPI app. Returns the app object."""
    import main  # noqa: PLC0415 — deliberately late, see module docstring

    return main.app


def walk_routes(routes, prefix: str = "", inherited: list | None = None):
    """Flatten FastAPI's included-router tree, reconstructing effective paths.

    FastAPI >= 0.115 keeps included routers as ``_IncludedRouter`` wrappers
    whose child routes no longer carry the include prefix. ``openapi()`` has
    the final paths but not the ``dependant`` tree we need, so we rebuild the
    paths ourselves from each wrapper's ``include_context``.

    Router-level dependencies (``include_router(..., dependencies=[...])``)
    are inherited by every child route, so they are carried down the tree.
    Without that, a route guarded only by its router looked unguarded - the
    detector understated the exposure of every gated surface.
    """
    out = []
    for route in routes:
        if type(route).__name__ == "_IncludedRouter":
            ctx = route.include_context
            deps = list(inherited or []) + list(getattr(ctx, "dependencies", None) or [])
            out.extend(
                walk_routes(
                    ctx.included_router.routes, prefix + (ctx.prefix or ""), deps
                )
            )
        else:
            full_path = prefix + (getattr(route, "path", "") or "")
            out.append((full_path, route, list(inherited or [])))
    return out


def _dependency_call(dep):
    """The callable behind a dependency.

    Two shapes appear: a resolved ``Dependant`` (with ``.call``) and a raw
    ``fastapi.params.Depends`` (with ``.dependency``) - the latter is what
    an ``include_router(..., dependencies=[...])`` gate looks like before
    FastAPI resolves it into the route's dependant tree.
    """
    call = getattr(dep, "call", None)
    if call is not None:
        return call
    return getattr(dep, "dependency", None)


def _is_authorize_call(call) -> bool:
    """Is this dependency an authorize() (or a router-level gated_route())?"""
    code = getattr(call, "__code__", None)
    if code is None:
        return False
    filename = code.co_filename.replace("\\", "/")
    if filename.endswith(AUTHORIZATION_FILE):
        return True
    if filename.endswith(TENANCY_CONTEXT_FILE) and code.co_name in GATED_ROUTE_NAMES:
        return True
    return False


def auth_kind(route, inherited: list | None = None) -> str:
    """Classify a route's guard: authorize | custom | none."""
    has_authorize = False
    has_dependency = False

    def check(dep) -> None:
        nonlocal has_authorize, has_dependency
        has_dependency = True
        if _is_authorize_call(_dependency_call(dep)):
            has_authorize = True

    # Router-level gates apply to every child route.
    for dep in inherited or []:
        check(dep)

    dependant = getattr(route, "dependant", None)
    if dependant is not None:

        def visit(dep) -> None:
            nonlocal has_authorize, has_dependency
            for child in getattr(dep, "dependencies", None) or []:
                check(child)
                visit(child)

        visit(dependant)

    if has_authorize:
        return "authorize"
    return "custom" if has_dependency else "none"


def classify(path: str) -> str:
    for module, prefixes in MODULE_RULES:
        for prefix in prefixes:
            if prefix == "/":
                if path == "/":
                    return module
            elif path == prefix or path.startswith(prefix.rstrip("/") + "/"):
                return module
    return "unclassified"


def collect(app):
    rows = []
    for full_path, route, inherited in walk_routes(app.routes):
        methods = getattr(route, "methods", None)
        kind = type(route).__name__
        tags = list(getattr(route, "tags", None) or [])

        if kind == "APIWebSocketRoute":
            methods = ["WS"]
        elif methods:
            methods = sorted(m for m in methods if m not in {"HEAD", "OPTIONS"})
        else:
            continue

        for method in methods:
            rows.append(
                {
                    "method": method,
                    "path": full_path,
                    "module": classify(full_path),
                    "auth": auth_kind(route, inherited),
                    "tags": ", ".join(tags) if tags else "—",
                    "name": getattr(route, "name", ""),
                }
            )
    rows.sort(key=lambda r: (r["module"], r["path"], r["method"]))
    return rows


def render(rows, *, today: str) -> str:
    total = len(rows)
    by_module = Counter(r["module"] for r in rows)
    by_auth = Counter(r["auth"] for r in rows)

    lines = [
        "# Multitenancy route inventory",
        "",
        "> **Generated file — do not edit by hand.**",
        "> Regenerate with `python scripts/inventory_routes.py --out ../docs/architecture/MULTITENANCY_ROUTE_INVENTORY.md` (from `backend/`).",
        f"> Generated: {today}",
        "",
        "This is the working checklist for the tenant-boundary audit described in",
        "[`MULTITENANCY.md`](./MULTITENANCY.md). Every route must end up classified as",
        "one of: **tenant-scoped**, **platform-level**, **public**, or **device-authenticated**",
        "with the decision recorded in `backend/app/core/tenancy/route_manifest.py`.",
        "",
        "## Summary",
        "",
        f"- Total operations: **{total}**",
        f"- Modules: **{len([m for m in by_module if m != 'unclassified'])}** (+ unclassified: {by_module.get('unclassified', 0)})",
        "",
        "| Guard | Count | Meaning |",
        "|---|---|---|",
        f"| `authorize` | {by_auth.get('authorize', 0)} | Uses `app.core.authorization.authorize()` — tenant context available |",
        f"| `custom` | {by_auth.get('custom', 0)} | Has a dependency, but not `authorize()` — needs manual review |",
        f"| `none` | {by_auth.get('none', 0)} | No dependency at all — public or unaudited, needs manual review |",
        "",
        "## Operations by module",
        "",
        "| Module | Ops | Scope |",
        "|---|---|---|",
    ]
    for module in sorted(by_module, key=lambda m: (m == "unclassified", -by_module[m])):
        lines.append(f"| `{module}` | {by_module[module]} | {MODULE_BLURB.get(module, '')} |")

    lines += ["", "## Routes needing an explicit tenancy decision", ""]
    lines.append(
        "Routes below are not guarded by `authorize()`. Each one must be declared "
        "`public`, `device`, `ticket`, or `platform` in the route manifest before "
        "Phase 2 is considered complete."
    )
    lines.append("")
    lines.append("| Method | Path | Module | Guard | Tags |")
    lines.append("|---|---|---|---|---|")
    for row in rows:
        if row["auth"] != "authorize":
            lines.append(
                f"| `{row['method']}` | `{row['path']}` | `{row['module']}` | `{row['auth']}` | {row['tags']} |"
            )

    for module in sorted({r["module"] for r in rows}):
        lines += ["", f"## `{module}`", "", "| Method | Path | Guard | Tags |", "|---|---|---|---|"]
        for row in rows:
            if row["module"] != module:
                continue
            lines.append(
                f"| `{row['method']}` | `{row['path']}` | `{row['auth']}` | {row['tags']} |"
            )

    lines.append("")
    return "\n".join(lines)


def print_summary(rows) -> None:
    by_module = Counter(r["module"] for r in rows)
    by_auth = Counter(r["auth"] for r in rows)
    print(f"total operations: {len(rows)}")
    print(f"guards: {dict(by_auth)}")
    print("modules:")
    for module, count in by_module.most_common():
        print(f"  {count:4d}  {module}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--out", type=Path, help="write markdown report to this path")
    parser.add_argument("--summary", action="store_true", help="print a short summary to stdout")
    args = parser.parse_args(argv)

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    app = load_app()
    rows = collect(app)

    report = render(rows, today=tenant_today().isoformat())

    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(report, encoding="utf-8")
        print(f"wrote {args.out} ({len(rows)} operations)")
    if args.summary or not args.out:
        print_summary(rows)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
