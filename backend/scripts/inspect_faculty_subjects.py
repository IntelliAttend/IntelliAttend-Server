import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db


async def run():
    print("--- Current Faculty (Sample) ---")
    async for doc in db.collection("faculties").limit(5).stream():
        print(f"ID: {doc.id}, Data: {doc.to_dict()}")

    print("\n--- Current Subjects (Sample) ---")
    async for doc in db.collection("subjects").limit(5).stream():
        print(f"ID: {doc.id}, Data: {doc.to_dict()}")


if __name__ == "__main__":
    asyncio.run(run())
