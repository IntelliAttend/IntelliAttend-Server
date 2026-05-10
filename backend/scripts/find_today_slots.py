import asyncio
import os
import sys
from datetime import datetime, timezone
sys.path.append(os.getcwd())
from app.core.firebase import db

async def find_today_slots():
    day = "Friday"
    print(f"🔍 Finding slots for {day}...")
    docs = await db.collection("timetable_slots").where("day_of_week", "==", day).get()
    
    if not docs:
        print(f"❌ No slots found for {day}")
        return

    for doc in docs:
        data = doc.to_dict()
        print(f"Slot ID: {doc.id}")
        print(f"  subject_id: {data.get('subject_id')}")
        print(f"  classroom_id: {data.get('classroom_id')}")
        print(f"  start_time: {data.get('start_time')}")
        print(f"  end_time: {data.get('end_time')}")
        print(f"  section_id: {data.get('section_id')}")
        print("-" * 20)

if __name__ == "__main__":
    asyncio.run(find_today_slots())
