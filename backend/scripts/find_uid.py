import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())

from google.cloud.firestore import FieldFilter

from app.core.firebase import db


async def find_uid():
    target_uid = "NWSIyS4tIKRmAC3NWm8UecjnJaY2"
    print(f"🔍 Searching for Firebase UID: {target_uid}...")

    collections = ["users", "faculties", "faculty", "students"]

    for coll_name in collections:
        print(f"Checking {coll_name}...")
        # Check by Doc ID
        doc = await db.collection(coll_name).document(target_uid).get()
        if doc.exists:
            print(
                f"✅ FOUND as Document ID in '{coll_name}': {doc.to_dict().get('email', 'No email')}"
            )

        # Check by field 'firebase_uid'
        query = (
            db.collection(coll_name)
            .where(filter=FieldFilter("firebase_uid", "==", target_uid))
            .stream()
        )
        async for doc in query:
            print(
                f"✅ FOUND as field 'firebase_uid' in '{coll_name}' doc '{doc.id}': {doc.to_dict().get('email', 'No email')}"
            )


if __name__ == "__main__":
    asyncio.run(find_uid())
