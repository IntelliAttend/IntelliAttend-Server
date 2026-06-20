
import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())


async def check_section_slots():
    section_id = "CSE_A_2026"
    print(f"🔍 Checking 'timetable_slots' for section_id='{section_id}':")
    print(f"Found {len(docs)} slots.")
    for doc in docs:
        print(f"📄 {doc.id}: {doc.to_dict()}")

if __name__ == "__main__":
    asyncio.run(check_section_slots())
