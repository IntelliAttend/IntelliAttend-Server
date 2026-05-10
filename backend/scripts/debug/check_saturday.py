import asyncio
import os
import sys

# Add backend to path
sys.path.append(os.getcwd())

async def check_saturday():
    from app.core.firebase import db
    sections = ['CSE-A', 'ci_2025_a', 'CSE_A_2025']
    print("📅 CHECKING SATURDAY SCHEDULE")
    
    for sid in sections:
        slots = await db.collection("timetable_slots") \
            .where("section_id", "==", sid) \
            .where("day_of_week", "==", "Saturday") \
            .get()
        print(f"Section '{sid}': {len(slots)} slots for Saturday.")
        for s in slots:
            d = s.to_dict()
            print(f"  - {d.get('subject_name')} ({d.get('start_time')} - {d.get('end_time')})")

if __name__ == "__main__":
    asyncio.run(check_saturday())
