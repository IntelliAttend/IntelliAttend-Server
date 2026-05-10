
import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db

async def check_all_slots():
    print("🔍 Checking ALL 'timetable_slots' for field types:")
    docs = await db.collection("timetable_slots").get()
    counts = {}
    for doc in docs:
        t = type(doc.to_dict().get("section_id"))
        counts[t] = counts.get(t, 0) + 1
        if t == list:
            print(f"⚠️  Array found in doc {doc.id}: {doc.to_dict().get('section_id')}")
    
    print(f"📊 Summary of types for 'section_id': {counts}")

if __name__ == "__main__":
    asyncio.run(check_all_slots())
