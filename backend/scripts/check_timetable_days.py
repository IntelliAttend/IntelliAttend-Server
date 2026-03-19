
import asyncio
import os
import sys

# Add backend to sys.path
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.firebase import db


async def check():
    docs = db.collection('timetable_slots').stream()
    days = set()
    async for doc in docs:
        days.add(doc.to_dict().get('day'))
    print(f"Days in timetable_slots: {days}")

if __name__ == "__main__":
    asyncio.run(check())
