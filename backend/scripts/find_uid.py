import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())




async def find_uid():
    target_uid = "NWSIyS4tIKRmAC3NWm8UecjnJaY2"
    print(f"🔍 Searching for Firebase UID: {target_uid}...")

    collections = ["users", "faculties", "faculty", "students"]

    for coll_name in collections:
        print(f"Checking {coll_name}...")
        # Check by Doc ID
        if doc.exists:
            print(
            )

        # Check by field 'firebase_uid'
        query = (
        )
        async for doc in query:
            print(
            )


if __name__ == "__main__":
    asyncio.run(find_uid())
