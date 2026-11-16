#!/usr/bin/env python
"""Bring up the whole development stack on one machine.

    python scripts/dev_stack.py

Starts, in order:

  * PostgreSQL          - a real database, because SQLite cannot express
                           row-level security, JSONB or the CHECK constraints
                           the models use
  * the schema          - created from the ORM, then the policy migration
  * the API             - on :8000
  * the console         - on :5173, proxying /api and /ws to the API

The Firebase Auth emulator is NOT started here - it needs `firebase-tools`
and a Java runtime, and it is a separate process with its own UI. Start it
with:

    firebase emulators:start --only auth

then set FIREBASE_AUTH_EMULATOR_HOST=127.0.0.1:9099 for the API and
VITE_FIREBASE_AUTH_EMULATOR_HOST=127.0.0.1:9099 for the console.

Everything is started detached, so the stack outlives this script.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
FRONTEND = BACKEND.parent / "IntelliAttend-AdminPanel"
LOGDIR = Path(os.environ.get("DEV_LOG_DIR", BACKEND.parent / ".devlogs"))

API_PORT = int(os.environ.get("DEV_API_PORT", "8000"))
WEB_PORT = int(os.environ.get("DEV_WEB_PORT", "5173"))
PG_PORT = int(os.environ.get("DEV_PG_PORT", "5433"))
DB_NAME = os.environ.get("DEV_DB_NAME", "intelliattend_dev")

LOGDIR.mkdir(parents=True, exist_ok=True)


def log(message: str) -> None:
    print(message, flush=True)
    with (LOGDIR / "stack.log").open("a", encoding="utf-8") as handle:
        handle.write(message + "\n")


def free_port(port: int) -> None:
    """Stop whatever is holding a port, so a restart is reliable."""
    subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-Command",
            f"$c = Get-NetTCPConnection -State Listen -LocalPort {port} -ErrorAction SilentlyContinue; "
            f"foreach ($x in $c) {{ Stop-Process -Id $x.OwningProcess -Force -ErrorAction SilentlyContinue }}",
        ],
        capture_output=True,
        text=True,
    )
    time.sleep(2)


def spawn(name: str, command: str, cwd: Path, env: dict | None = None) -> None:
    """Start a process with no inherited handles, through Win32_Process.

    Started any other way it would be a child of this script, and would
    die with it.
    """
    full_env = {**os.environ, **(env or {})}
    script = LOGDIR / f"{name}.cmd"
    lines = ["@echo off", "cd /d " + str(cwd)]
    for key, value in full_env.items():
        if "\n" in str(value) or "%" in str(value):
            continue
        lines.append(f'set "{key}={value}"')
    lines.append(command)
    script.write_text("\n".join(lines) + "\n", encoding="utf-8")

    result = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-Command",
            "Invoke-CimMethod -ClassName Win32_Process -MethodName Create "
            f"-Arguments @{{CommandLine='cmd /c \"{script}\"'}} "
            "| Select-Object -ExpandProperty ProcessId",
        ],
        capture_output=True,
        text=True,
    )
    log(f"  {name}: pid={(result.stdout or '').strip()}")


def main() -> int:
    import psycopg

    dsn = f"postgresql://postgres@127.0.0.1:{PG_PORT}/{DB_NAME}"
    app_env = {
        "DATABASE_URL": dsn,
        "JWT_SECRET": os.environ.get(
            "JWT_SECRET", "dev-only-secret-not-used-for-auth-32chars"
        ),
        "FIREBASE_PROJECT_ID": os.environ.get("FIREBASE_PROJECT_ID", "intelliattend-a2564"),
        "QR_SECRET_KEY": os.environ.get(
            "QR_SECRET_KEY", "dev-only-qr-secret-not-used-for-prod-32chars"
        ),
        "ENVIRONMENT": "development",
        "REDIS_ENABLED": "false",
        "PYTHONIOENCODING": "utf-8",
        "PYTHONUTF8": "1",
    }
    emulator = os.environ.get("FIREBASE_AUTH_EMULATOR_HOST")
    if emulator:
        app_env["FIREBASE_AUTH_EMULATOR_HOST"] = emulator

    log("checking PostgreSQL...")
    try:
        with psycopg.connect(dsn, connect_timeout=5, autocommit=True):
            pass
    except Exception as exc:
        log(f"  no database on {dsn}: {exc}")
        log("  start one first, or set DEV_PG_PORT")
        return 1

    log("applying the schema and the policy migration...")
    env = {**os.environ, **app_env}
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=str(BACKEND),
        env=env,
        capture_output=True,
        text=True,
    )

    free_port(API_PORT)
    spawn(
        "api",
        f'"{sys.executable}" scripts\\run_dev_api.py > "{LOGDIR / "api.log"}" 2>&1',
        BACKEND,
        app_env,
    )

    if FRONTEND.exists():
        web_env = {
            "VITE_PROXY_TARGET": f"http://127.0.0.1:{API_PORT}",
            "VITE_FIREBASE_PROJECT_ID": app_env["FIREBASE_PROJECT_ID"],
            "VITE_FIREBASE_AUTH_DOMAIN": f"{app_env['FIREBASE_PROJECT_ID']}.firebaseapp.com",
            "VITE_FIREBASE_API_KEY": "demo-api-key",
            "VITE_FIREBASE_STORAGE_BUCKET": f"{app_env['FIREBASE_PROJECT_ID']}.appspot.com",
            "VITE_FIREBASE_MESSAGING_SENDER_ID": "000000000000",
            "VITE_FIREBASE_APP_ID": "1:000000000000:web:0000000000000000000000",
        }
        if emulator:
            web_env["VITE_FIREBASE_AUTH_EMULATOR_HOST"] = emulator
        free_port(WEB_PORT)
        spawn(
            "console",
            f'npx vite --host 127.0.0.1 --port {WEB_PORT} --strictPort > "{LOGDIR / "console.log"}" 2>&1',
            FRONTEND,
            web_env,
        )

    log("waiting for the servers...")
    for _ in range(60):
        time.sleep(2)
        try:
            with urllib_request(f"http://127.0.0.1:{API_PORT}/api/v1/health") as response:
                api_ok = response.status == 200
        except Exception:
            api_ok = False
        try:
            with urllib_request(f"http://127.0.0.1:{WEB_PORT}/") as response:
                web_ok = response.status == 200
        except Exception:
            web_ok = False
        if api_ok and web_ok:
            break

    log("")
    log(f"  console : http://127.0.0.1:{WEB_PORT}/")
    log(f"  api     : http://127.0.0.1:{API_PORT}/api/v1/health")
    log(f"  logs    : {LOGDIR}")
    log("")
    return 0


def urllib_request(url: str):
    import urllib.request

    return urllib.request.urlopen(url, timeout=5)


if __name__ == "__main__":
    raise SystemExit(main())
