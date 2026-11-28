#!/usr/bin/env python
"""Seed an institution's roles, and give its people the roles they already had.

    python scripts/seed_roles.py --institution mrcet
    python scripts/seed_roles.py --all

What it does, per institution:

  * materialises the platform's roles (principal, admin, HOD, faculty, …)
    into ``institution_roles``, with their permissions in
    ``institution_role_permissions``;
  * copies each person's existing ``users.role`` into ``user_roles``, so
    the two agree.

Both steps are idempotent. A role the institution has renamed is left
alone; a person who already holds a role is not given it twice.

After this, the institution's own role configuration governs who may do
what, and ``scripts/rehearse_rls_cutover.py`` and the admin console both
read it.

Run with the campus on the stack - the seeders write tenant data, so they
have to say which campus:

    SEED_INSTITUTION_ID=mrcet python scripts/seed_roles.py --all
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

logger = logging.getLogger(__name__)


async def seed(institution_id: str, preset: str) -> dict[str, int]:
    from sqlalchemy import select

    from app.core.database import get_session_factory
    from app.core.rbac.system_roles import (
        seed_institution_roles,
        seed_user_role_assignments,
    )
    from app.models.institution import Institution

    factory = get_session_factory()
    async with factory() as session:
        if await session.get(Institution, institution_id) is None:
            logger.warning("no institution %s - skipping", institution_id)
            return {"roles": 0, "assignments": 0}

        roles = await seed_institution_roles(
            session, institution_id, preset_key=preset, actor="seed_roles"
        )
        assignments = await seed_user_role_assignments(
            session, institution_id, actor="seed_roles"
        )
        await session.commit()
        return {"roles": roles, "assignments": assignments}


async def seed_all(preset: str) -> list[tuple[str, dict[str, int]]]:
    from sqlalchemy import select

    from app.core.database import get_session_factory
    from app.models.institution import Institution

    factory = get_session_factory()
    async with factory() as session:
        ids = [
            row.id
            for row in (
                await session.execute(select(Institution.id).order_by(Institution.id))
            )
            .scalars()
            .all()
        ]
    out = []
    for institution_id in ids:
        out.append((institution_id, await seed(institution_id, preset)))
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--institution", help="one institution id")
    parser.add_argument("--all", action="store_true", help="every institution")
    parser.add_argument(
        "--preset",
        default="departmental",
        help="the starting role set (solo_operator, departmental, committee)",
    )
    args = parser.parse_args()

    if not args.institution and not args.all:
        parser.error("pass --institution or --all")

    logging.basicConfig(level=logging.INFO)

    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

    if args.all:
        results = asyncio.run(seed_all(args.preset))
        for institution_id, counts in results:
            print(f"  {institution_id}: {counts['roles']} role(s), {counts['assignments']} assignment(s)")
    else:
        counts = asyncio.run(seed(args.institution, args.preset))
        print(
            f"  {args.institution}: {counts['roles']} role(s), "
            f"{counts['assignments']} assignment(s)"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
