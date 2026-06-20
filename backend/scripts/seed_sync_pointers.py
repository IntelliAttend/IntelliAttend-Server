"""
Migration Script: Seed sync_pointers Collection

Creates a sync_pointers/{faculty_id} document for every existing faculty member.
This is a one-time migration run before deploying the Cloud Functions.

Usage:
    cd backend
    python -m scripts.seed_sync_pointers

What it does:
    1. Reads all documents from the 'faculty' collection
    2. For each faculty, creates sync_pointers/{faculty_id} with:
       - last_updated: current server timestamp
       - changed_fields: ["initial_seed"]
       - seeded_at: current server timestamp
    3. Reports success/failure counts

Safe to run multiple times — uses set(..., merge=True) so existing docs
are not overwritten (they keep their real last_updated from actual changes).
"""

import asyncio
import sys
import os

# Add backend to path so we can import app modules
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))



async def seed_sync_pointers():
    """Seed sync_pointers for all existing faculty."""
    print("=" * 60)
    print("Migration: Seed sync_pointers Collection")
    print("=" * 60)

    # Step 1: Fetch all faculty
    print("\n[1/3] Fetching all faculty documents...")
    faculty_docs = [doc async for doc in faculty_stream]
    print(f"      Found {len(faculty_docs)} faculty documents")

    if not faculty_docs:
        print("\n      No faculty found. Nothing to seed.")
        return

    # Step 2: Create sync_pointers for each
    print("\n[2/3] Creating sync_pointers documents...")
    created = 0
    updated = 0
    errors = 0
    batch = db.batch()
    batch_size = 0
    MAX_BATCH = 500

    for doc in faculty_docs:
        faculty_id = doc.id

        # Check if already exists
        if existing.exists:
            updated += 1
            print(f"      SKIP: {faculty_id} (already exists)")
            continue

            "changed_fields": ["initial_seed"],
            "faculty_id": faculty_id,
        })
        batch_size += 1

        if batch_size >= MAX_BATCH:
            await batch.commit()
            created += batch_size
            batch_size = 0
            batch = db.batch()

    # Commit final batch
    if batch_size > 0:
        await batch.commit()
        created += batch_size

    # Step 3: Report
    print(f"\n[3/3] Migration complete!")
    print(f"      Created:  {created}")
    print(f"      Skipped:  {updated} (already existed)")
    print(f"      Errors:   {errors}")
    print(f"      Total:    {len(faculty_docs)} faculty processed")

    # Verify
    print("\n[Verify] Reading back sample pointers...")
    verify_docs = [doc async for doc in verify_stream]
    for vdoc in verify_docs:
        data = vdoc.to_dict()
        print(f"      sync_pointers/{vdoc.id}:")

    print(f"\n      Total sync_pointers: {len(verify_docs)} (sample shown)")

    print("\n" + "=" * 60)
    print("Done. Deploy Cloud Functions next:")
    print("  cd cloud-functions && firebase deploy --only functions")
    print("=" * 60)


if __name__ == "__main__":
    asyncio.run(seed_sync_pointers())
