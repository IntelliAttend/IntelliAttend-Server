
import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db

async def check_section_slots():
    section_id = "CSE_A_2026"
    print(f"🔍 Checking 'timetable_slots' for section_id='{section_id}':")
    docs = await db.collection("timetable_slots").where("section_id", "==", section_id).get()
    print(f"Found {len(docs)} slots.")
    for doc in docs:
        print(f"📄 {doc.id}: {doc.to_dict()}")

if __name__ == "__main__":
    asyncio.run(check_section_slots())
