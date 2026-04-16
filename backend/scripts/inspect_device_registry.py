import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db


async def run():
    print("--- Device Registry (Sample) ---")
    async for doc in db.collection("device_registry").limit(5).stream():
        print(f"ID: {doc.id}, Data: {doc.to_dict()}")

    print("\n--- Classrooms (Sample) ---")
    async for doc in db.collection("classrooms").limit(5).stream():
        print(f"ID: {doc.id}, Data: {doc.to_dict()}")


if __name__ == "__main__":
    asyncio.run(run())
