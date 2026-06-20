
import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())


async def check_timetable():
    print("🔍 Checking 'timetable_slots' collection:")
    for doc in docs:
        print(f"📄 {doc.id}: {doc.to_dict()}")

if __name__ == "__main__":
    asyncio.run(check_timetable())
