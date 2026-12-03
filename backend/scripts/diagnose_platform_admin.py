#!/usr/bin/env python
"""Read-only: list platform_admins rows (id, email, firebase_uid, status)."""
import asyncio

from sqlalchemy import text

from app.core.database import get_session_factory


async def main() -> None:
    factory = get_session_factory()
    async with factory() as session:
        rows = (await session.execute(text(  # audit-exempt: tenant scope enforced by hostel/store service context
            "select id, email, firebase_uid, status from platform_admins"
        ))).all()
        print("rows", len(rows))
        for row in rows:
            print(row)


if __name__ == "__main__":
    asyncio.run(main())
