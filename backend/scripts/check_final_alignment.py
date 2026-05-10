import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db


async def check_fields():
    print("🔬 Checking 'faculty_stats'...")
    async for doc in db.collection("faculty_stats").limit(1).stream():
        print(f"  Stats Doc: {doc.to_dict()}")

    print("\n🔬 Checking 'courses'...")
    async for doc in db.collection("subjects").limit(1).stream():
        print(f"  Course Doc: {doc.to_dict()}")

    print("\n🔬 Checking 'faculties'...")
    async for doc in db.collection("faculties").limit(1).stream():
        print(f"  Faculty Doc: {doc.to_dict()}")


if __name__ == "__main__":
    asyncio.run(check_fields())
