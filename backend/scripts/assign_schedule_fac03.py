import asyncio
import os
import sys
from datetime import datetime

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db


async def run():
    print("🚀 Assigning schedule to FAC03 (Dr. Gurunadham) for Friday Slot 2...")

    sec_id = "ci_2025_a"
    fac_id = "FAC03"  # Faculty record shows user_id is FAC03
    sub_id = "R22A0517"  # BDA
    room_id = "room_4208"
    day = "Friday"
    slot_num = 2
    start_t = "10:30"
    end_t = "11:30"

    slot_id = f"slot_{sec_id}_{day[:3].lower()}_{slot_num}"

    await db.collection("timetable_slots").document(slot_id).set(
        {
            "section_id": sec_id,
            "subject_id": sub_id,
            "faculty_ids": [fac_id],
            "classroom_id": room_id,
            "day_of_week": day,
            "slot_number": slot_num,
            "start_time": start_t,
            "end_time": end_t,
            "is_lab": False,
            "created_at": datetime.now(),
        }
    )

    print(f"✅ Assigned {sub_id} to {fac_id} in {room_id} for {day} Slot {slot_num}")


if __name__ == "__main__":
    asyncio.run(run())
