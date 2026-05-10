import asyncio
import logging
import os

from google.cloud import firestore

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("SequentialMigration")

os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = (
    "/Users/balaseetharamanjaneyulu/Dev/IntelliAttend-Server/backend/intelliattend-a2564-firebase-adminsdk-fbsvc-7f2846438c.json"
)


async def map_faculty_sequentially():
    db = firestore.AsyncClient(project="intelliattend-a2564")
    logger.info("🚀 Starting sequential faculty re-mapping...")

    # 1. Gather all existing faculty records from 'faculty' collection
    # (These are the source of truth with the names)
    faculty_docs = await db.collection("faculties").get()

    unique_faculty = []
    seen_ids = set()

    for doc in faculty_docs:
        # Ignore the accidental generic 'FACULTY' or 'faculty' doc if it exists
        if doc.id.upper() == "FACULTY":
            continue

        data = doc.to_dict()
        # We want to be deterministic, so we include original ID as a sort key
        unique_faculty.append(
            {
                "original_id": doc.id,
                "data": data,
                "name": (data.get("name") or data.get("display_name") or doc.id).strip(),
            }
        )
        seen_ids.add(doc.id)

    # 2. Sort by name or original ID for a stable sequence
    unique_faculty.sort(key=lambda x: (x["name"].lower(), x["original_id"]))

    # 3. Perform Mapping
    for i, entry in enumerate(unique_faculty, 1):
        new_fac_id = f"FAC{i:02d}"  # FAC01, FAC02...
        logger.info(f"🎭 Mapping '{entry['name']}' ({entry['original_id']}) -> {new_fac_id}")

        data = entry["data"]
        data["id"] = new_fac_id
        data["user_id"] = new_fac_id
        data["role"] = "faculty"

        # Sync BOTH collections
        # A. Update 'faculty' collection
        await db.collection("faculties").document(new_fac_id).set(data, merge=True)
        if entry["original_id"] != new_fac_id:
            await db.collection("faculties").document(entry["original_id"]).delete()

        # B. Sync 'users' collection (The Auth anchor)
        # First, try to find the corresponding user doc by email or name if old ID is missing
        user_doc_to_delete = entry["original_id"]

        # Create new user record
        await db.collection("users").document(new_fac_id).set(data, merge=True)

        # Cleanup old user records (handle multiple variants if they exist)
        variants = [
            entry["original_id"],
            entry["original_id"] + "_user",
            entry["original_id"] + "_USER",
        ]
        for v in variants:
            await db.collection("users").document(v).delete()

    # 4. Final Cleanup: Delete the corrupted 'FACULTY' documents
    await db.collection("users").document("FACULTY").delete()
    await db.collection("faculties").document("FACULTY").delete()
    await db.collection("users").document("faculty").delete()
    await db.collection("faculties").document("faculty").delete()

    logger.info(f"✅ Re-mapped {len(unique_faculty)} faculty records to FACXX sequence.")


if __name__ == "__main__":
    asyncio.run(map_faculty_sequentially())
