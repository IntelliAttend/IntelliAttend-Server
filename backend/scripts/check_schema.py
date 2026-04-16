import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db


async def check_schema():
    print("🔬 Checking 'subjects' schema:")
    async for doc in db.collection("subjects").limit(1).stream():
        print(f"  ID: {doc.id} | Data: {doc.to_dict()}")

    print("\n🔬 Checking 'sections' schema:")
    async for doc in db.collection("sections").limit(1).stream():
        print(f"  ID: {doc.id} | Data: {doc.to_dict()}")

    print("\n🔬 Checking 'students' schema:")
    async for doc in db.collection("students").limit(1).stream():
        print(f"  ID: {doc.id} | Data: {doc.to_dict()}")


if __name__ == "__main__":
    asyncio.run(check_schema())
