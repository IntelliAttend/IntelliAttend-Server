import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db


async def check_timetables():
    print("🔬 Checking 'timetables' for FAC03...")
    query = db.collection("timetable_slots").where("faculty_id", "==", "FAC03").stream()
    async for doc in query:
        print(f"  ID: {doc.id} | Data: {doc.to_dict()}")


if __name__ == "__main__":
    asyncio.run(check_timetables())
