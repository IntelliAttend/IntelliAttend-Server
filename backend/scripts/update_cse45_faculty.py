import asyncio
import os
import sys

sys.path.append(os.getcwd())

from app.core.firebase import db


async def update_cse45_faculty():
    print("🔍 Finding all CSE-45 timetable slots...")

    docs = await db.collection("timetable_slots").where("classroom_id", "==", "CSE-45").get()

    if not docs:
        print("❌ No timetable slots found for CSE-45")
        return

    faculty_id = "fac03@mrcet.ac.in"
    updated_count = 0

    for doc in docs:
        data = doc.to_dict()
        current_faculty = data.get("faculty_id", "NOT SET")
        print(f"📝 Updating slot '{doc.id}' ({data.get('subject_id', 'Unknown')}): faculty '{current_faculty}' -> '{faculty_id}'")

        await db.collection("timetable_slots").document(doc.id).update({
            "faculty_id": faculty_id,
        })
        updated_count += 1

    print(f"✅ Updated {updated_count} slots for CSE-45")
    print("🏁 Done!")


if __name__ == "__main__":
    asyncio.run(update_cse45_faculty())
