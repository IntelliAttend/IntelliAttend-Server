import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db


async def run():
    print("--- Timetable Slots (Sample) ---")
    async for doc in db.collection("timetable_slots").limit(3).stream():
        print(f"ID: {doc.id}, Data: {doc.to_dict()}")


if __name__ == "__main__":
    asyncio.run(run())
