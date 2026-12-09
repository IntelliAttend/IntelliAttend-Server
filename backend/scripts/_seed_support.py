"""Apply a campus to a seeder's writes, and run it on Windows.

Every tenant write has to say which campus it is for, so the seeders take
one. The Windows loop policy is here because psycopg cannot use the
default Proactor loop in async mode.
"""

import asyncio
import os
import sys


def prepare_loop() -> None:
    """Windows needs the selector loop for psycopg's async mode."""
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())


def seed_campus(default: str = "devcampus") -> str:
    """The campus the seeder writes for."""
    return os.environ.get("SEED_INSTITUTION_ID", default)


def run(coro) -> object:
    """Run a coroutine the way a seeder needs to."""
    prepare_loop()
    return asyncio.run(coro)
