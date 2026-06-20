"""One-time migration: backfill `classrooms` docs from `rooms` collection.

The codebase has a legacy dual-collection pattern where some `classroom_id`
references point to `rooms` docs instead of `classrooms`. This script:

1. Iterates every document in `rooms`
2. If `classrooms/{id}` doesn't exist, creates it with the relevant fields
3. Reports what was migrated

After this runs, the fallback lookup in `_get_board_context` can be removed (already removed).
"""

import asyncio
import logging
import os
import sys

sys.path.append(os.getcwd())


logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("migrate_rooms_to_classrooms")


async def migrate():
    # Need the async Firestore client directly (not through app.core.firebase
    # to avoid circular init issues in scripts).
    from app.core.config import settings
    import firebase_admin

    initialize_firebase()
    app = firebase_admin.get_app()
    db = AsyncClient(project=app.project_id)

    created = 0
    skipped = 0
    errors = 0

    async for room_ref in rooms_docs:
        room_id = room_ref.id

        if classroom_snapshot.exists:
            skipped += 1
            continue

        if not room_snapshot.exists:
            skipped += 1
            continue

        room_data = room_snapshot.to_dict()

        classroom_data = {
                or room_id,
            "migrated_from_rooms": True,
        }

        try:
            logger.info("Created classrooms/%s from rooms/%s", room_id, room_id)
            created += 1
        except Exception as e:
            logger.error("Failed to migrate rooms/%s: %s", room_id, e)
            errors += 1

    logger.info(
        "Migration complete: %d created, %d skipped (already exist), %d errors",
        created, skipped, errors,
    )
    return created, skipped, errors


if __name__ == "__main__":
    asyncio.run(migrate())
