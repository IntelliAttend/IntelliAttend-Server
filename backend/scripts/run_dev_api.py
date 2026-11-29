"""Run the API on a Windows development machine.

uvicorn's own loop factory returns ``asyncio.ProactorEventLoop`` on
Windows:

    def asyncio_loop_factory(use_subprocess=False):
        if sys.platform == "win32" and not use_subprocess:
            return asyncio.ProactorEventLoop
        return asyncio.SelectorEventLoop

psycopg cannot use the Proactor loop in async mode, so against PostgreSQL
the application fails to start with *"Psycopg cannot use the
'ProactorEventLoop' to run in async mode"*. The Linux container the
application actually runs in uses the selector loop.

This launcher gives uvicorn a loop factory that matches the container's
behaviour, so a Windows developer gets the same thing.

    python scripts/run_dev_api.py
"""

from __future__ import annotations

import asyncio
import os
import sys


def selector_loop_factory(use_subprocess: bool = False) -> asyncio.AbstractEventLoop:
    """A loop psycopg can actually use on Windows."""
    return asyncio.SelectorEventLoop()


def main() -> int:
    backend = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sys.path.insert(0, backend)
    os.chdir(backend)

    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

    import uvicorn

    uvicorn.run(
        "main:app",
        host=os.environ.get("DEV_API_HOST", "127.0.0.1"),
        port=int(os.environ.get("DEV_API_PORT", "8000")),
        log_level=os.environ.get("DEV_API_LOG_LEVEL", "info"),
        loop="scripts.run_dev_api:selector_loop_factory",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
