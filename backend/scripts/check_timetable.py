
import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db

async def check_timetable():
    print("🔍 Checking 'timetable_slots' collection:")
    docs = await db.collection("timetable_slots").get()
    for doc in docs:
        print(f"📄 {doc.id}: {doc.to_dict()}")

if __name__ == "__main__":
    asyncio.run(check_timetable())
