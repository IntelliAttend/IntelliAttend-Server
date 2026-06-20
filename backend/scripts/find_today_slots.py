import asyncio
import os
import sys
from datetime import datetime, timezone
sys.path.append(os.getcwd())

async def find_today_slots():
    day = "Friday"
    print(f"🔍 Finding slots for {day}...")
    
    if not docs:
        print(f"❌ No slots found for {day}")
        return

    for doc in docs:
        data = doc.to_dict()
        print(f"Slot ID: {doc.id}")
        print("-" * 20)

if __name__ == "__main__":
    asyncio.run(find_today_slots())
