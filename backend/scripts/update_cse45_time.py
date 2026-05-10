import asyncio
import os
import sys

sys.path.append(os.getcwd())

from app.core.firebase import db


async def update_cse45_time():
    print("🔍 Finding CSE-45 Sunday slot...")

    docs = await db.collection("timetable_slots").where("classroom_id", "==", "CSE-45").where("day_of_week", "==", "Sunday").get()

    if not docs:
        print("❌ No Sunday slot found for CSE-45")
        return

    for doc in docs:
        data = doc.to_dict()
        print(f"📝 Updating slot '{doc.id}': {data.get('start_time')} - {data.get('end_time')} -> 21:35 - 22:35")

        await db.collection("timetable_slots").document(doc.id).update(
            {
                "start_time": "22:22",
                "end_time": "23:22",
            }
        )
        print(f"✅ Updated slot '{doc.id}' to 22:22-23:22")

    print("🏁 Done!")


if __name__ == "__main__":
    asyncio.run(update_cse45_time())
