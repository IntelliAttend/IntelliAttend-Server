#!/usr/bin/env python3
"""Staging smoke suite — stdlib only, no dependencies, exits non-zero on failure.

Run after every staging deploy (wired into deploy-staging.yml):

    python3 scripts/staging_smoke.py http://68.183.83.100:8001
    python3 scripts/staging_smoke.py https://api-staging.intelliattend.app

What it proves before code may be promoted to school-main:
  1. App boots and answers /api/v1/health
  2. Database reachable and real (/api/v1/health/db)
  3. Redis + Postgres ready (readiness endpoint)   ← prod parity check
  4. OpenAPI still exposes the routes every client depends on (contract)
  5. Protected endpoints reject anonymous callers with 401/403 — NOT 500
  6. Unknown routes 404 (router table intact, no catch-all masking)

Exit code 0 = staging is healthy & contract-intact. Anything else = DO NOT PROMOTE.
"""

from __future__ import annotations

import json
import ssl
import sys
import urllib.error
import urllib.request

# ── Contract: routes that MUST exist (old mobile apps / SmartBoards depend) ──
REQUIRED_OPENAPI_FRAGMENTS = [
    "/api/v1/auth",  # login/OTP — every client
    "/api/v1/board",  # SmartBoard surface (provisioning, updates)
    "/api/v1/session",  # attendance sessions
    "/api/v2/admin/students",  # admin panel
    "/api/v2/admin/faculties",
    "/api/v2/admin/timetable-slots",
    "/api/v2/admin/leaves",
    "/api/v2/admin/smartboards",
    "/api/v2/admin/sections",
]

# ── Endpoints that must exist AND reject anonymous callers (401/403, never 5xx) ──
PROTECTED_GETS = [
    "/api/v2/admin/students",
    "/api/v2/admin/timetable-slots",
    "/api/v2/admin/leaves",
    "/api/v2/admin/smartboards",
    "/api/v1/session/active",  # GET /api/v1/session does not exist; active is the guarded sessions list
]

TIMEOUT = 15
failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    line = "PASS" if ok else "FAIL"
    print(f"  [{line}] {name}" + (f" — {detail}" if detail else ""))
    if not ok:
        failures.append(name)


# The merged OpenAPI spec is >550 KB. The old 500 KB cap truncated it and
# made the smoke test report "openapi: valid JSON - could not parse spec".
MAX_BODY_BYTES = 5_000_000


def fetch(base: str, path: str, ctx: ssl.SSLContext | None):
    """Return (status_code|None, body_text). status None = connection error."""
    req = urllib.request.Request(
        base + path, headers={"User-Agent": "intelliattend-staging-smoke/1.0"}
    )
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT, context=ctx) as resp:
            return resp.status, resp.read(MAX_BODY_BYTES).decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read(MAX_BODY_BYTES).decode("utf-8", "replace")
        except Exception:
            body = ""
        return exc.code, body
    except Exception as exc:  # DNS/conn refused/timeout
        return None, f"{type(exc).__name__}: {exc}"


def json_body(body: str):
    try:
        return json.loads(body)
    except Exception:
        return None


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 2

    base = sys.argv[1].rstrip("/")
    # Accept --insecure for self-signed/IP-based staging endpoints.
    ctx = ssl.create_default_context()
    if "--insecure" in sys.argv:
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE

    print(f"Staging smoke → {base}\n")

    # ── 1. Liveness ─────────────────────────────────────────────────────────
    status, body = fetch(base, "/api/v1/health", ctx)
    data = json_body(body) if status == 200 else None
    check(
        "health: /api/v1/health returns 200",
        status == 200,
        f"got {status} {body[:120]}",
    )
    check(
        "health: status==ok",
        isinstance(data, dict) and data.get("status") == "ok",
        str(data)[:120],
    )

    # ── 2. Database ─────────────────────────────────────────────────────────
    status, body = fetch(base, "/api/v1/health/db", ctx)
    data = json_body(body)
    check(
        "database: /api/v1/health/db reachable",
        status == 200,
        f"got {status} {body[:120]}",
    )
    check(
        "database: live query succeeded",
        isinstance(data, dict) and data.get("status") == "ok",
        f"db={data.get('database') if isinstance(data, dict) else body[:120]}",
    )

    # ── 3. Readiness: postgres + redis (prod-parity) ───────────────────────
    ready_ok = False
    ready_detail = "neither readiness endpoint answered"
    for path in ("/api/v1/health/ready", "/health/ready"):
        status, body = fetch(base, path, ctx)
        if status == 200:
            data = json_body(body) or {}
            deps = data.get("dependencies", {})
            pg = str(deps.get("postgres", "")).lower()
            rd = str(deps.get("redis", "")).lower()
            ready_ok = pg == "ready" and rd == "ready"
            ready_detail = f"{path}: postgres={pg or '?'} redis={rd or '?'}"
            break
        ready_detail = f"{path}: {status}"
    check("readiness: postgres AND redis ready", ready_ok, ready_detail)

    # ── 4. OpenAPI contract ────────────────────────────────────────────────
    status, body = fetch(base, "/openapi.json", ctx)
    check("openapi: served", status == 200, f"got {status}")
    spec = json_body(body) if status == 200 else None
    if isinstance(spec, dict):
        paths = " ".join(spec.get("paths", {}).keys())
        for fragment in REQUIRED_OPENAPI_FRAGMENTS:
            check(
                f"contract: route exists {fragment}",
                fragment in paths,
                "missing from openapi" if fragment not in paths else "",
            )
    else:
        check("openapi: valid JSON", False, "could not parse spec")

    # ── 5. Swagger UI ──────────────────────────────────────────────────────
    status, _ = fetch(base, "/docs", ctx)
    check("docs: /docs returns 200", status == 200, f"got {status}")

    # ── 6. Protected routes: 401/403, never 5xx / 200 ──────────────────────
    for path in PROTECTED_GETS:
        status, body = fetch(base, path, ctx)
        check(
            f"auth guard: {path}",
            status in (401, 403),
            f"got {status} {body[:80]}",
        )

    # ── 7. Unknown route → 404 (no catch-all masking breakage) ─────────────
    status, _ = fetch(base, "/definitely-not-a-real-route-xyz", ctx)
    check("routing: unknown path returns 404", status == 404, f"got {status}")

    # ── Summary ────────────────────────────────────────────────────────────
    total = len(failures)
    print()
    if total == 0:
        print("SMOKE RESULT: ALL GREEN — staging is healthy, contract intact.")
        return 0
    print(f"SMOKE RESULT: {total} FAILURE(S):")
    for name in failures:
        print(f"  - {name}")
    print("DO NOT PROMOTE to school-main until green.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
