import asyncio
import os
import sys

sys.path.append(os.getcwd())



async def update_cse45_faculty():
    print("🔍 Finding all CSE-45 timetable slots...")


    if not docs:
        print("❌ No timetable slots found for CSE-45")
        return

    faculty_id = "fac03@mrcet.ac.in"
    updated_count = 0

    for doc in docs:
        data = doc.to_dict()

            "faculty_id": faculty_id,
        })
        updated_count += 1

    print(f"✅ Updated {updated_count} slots for CSE-45")
    print("🏁 Done!")


if __name__ == "__main__":
    asyncio.run(update_cse45_faculty())
