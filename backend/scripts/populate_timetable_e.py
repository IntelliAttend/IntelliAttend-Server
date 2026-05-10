import asyncio
import os
import sys
from datetime import datetime

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db

# 1. CORRECT SLOT TIMES (24-Hour Format)
SLOT_TIMES = {
    "1": ("09:30", "10:20"),
    "2": ("10:20", "11:10"),
    "3": ("11:20", "12:10"),
    "4": ("12:50", "13:50"),
    "5": ("13:50", "14:50"),
    "6": ("14:50", "15:50"),
}

SECTION_E_DATA = {
    "meta": {
        "sec_id": "ci_2025_e",
        "room": "4103",
        "teacher": "Ms PRIYA ANIKET",
        "phone": "7757025318",
    },
    "allocations": {
        "FSD": ("R22A0513", ["Ms. P SWAPNA"]),
        "BDA": ("R22A0525", ["Dr. M GAYATRI"]),
        "KRR": ("R22A6604", ["G ARCHANA"]),
        "IOTA": ("R22A6616", ["K Bhavana"]),
        "SL": ("R22A69", ["Ms. PRIYA ANKIT"]),
        "PSD": ("R22A0085", ["H&S"]),
    },
    "schedule": {
        "Monday": ["KRR", "BDA", "FSD", "IOTA", "SL", "KRR"],
        "Tuesday": ["IOTA", "KRR", "FSD", "SL", "BDA", "FSD"],
        "Wednesday": ["BDA", "KRR", "FSD", "BDA", "SL", "IOTA"],
        "Thursday": ["SL", "IOTA", "KRR", "SL", "BDA", "FSD"],
        "Friday": ["IOTA", "BDA", "FSD", "IOTA", "SL", "KRR"],
        "Saturday": ["SL", "IOTA", "BDA", "FSD", "KRR", "SL"],
    },
}


def slugify(text):
    return text.lower().replace(" ", "_").replace(".", "").replace("&", "and")


async def run():
    print("🚀 Populating Section E Timetable (Spatial Flattening)...")

    meta = SECTION_E_DATA["meta"]
    allocs = SECTION_E_DATA["allocations"]
    schedule = SECTION_E_DATA["schedule"]
    sec_id = meta["sec_id"]
    room_id = f"room_{meta['room']}"

    # 1. Ensure Room 4103 exists
    print(f"📦 Preparing classroom {room_id}...")
    await db.collection("classrooms").document(room_id).set(
        {
            "classroom_id": room_id,
            "room_number": meta["room"],
            "building": "Block 4",
            "campus_id": "mrcet_main",
            "capacity": 70,
            "created_at": datetime.now(),
        },
        merge=True,
    )

    # 2. Update Section Meta
    cic_id = f"faculty_{slugify(meta['teacher'])}"
    await db.collection("sections").document(sec_id).update(
        {
            "class_teacher_id": cic_id,
            "class_teacher_name": meta["teacher"],
            "class_teacher_contact": meta["phone"],
            "default_classroom_id": room_id,
        }
    )

    # 3. Faculty & Subjects
    alias_to_subject = {}
    alias_to_faculty = {}

    for alias, (sub_code, faculty_names) in allocs.items():
        # Subject
        await db.collection("subjects").document(sub_code).set(
            {
                "subject_id": sub_code,
                "subject_code": sub_code,
                "department_id": "dept_ci_001",
                "academic_year": 3,
                "created_at": datetime.now(),
            },
            merge=True,
        )

        # Faculty
        faculty_ids = []
        for f_name in faculty_names:
            if f_name != "H&S":
                f_id = f"faculty_{slugify(f_name)}"
                await db.collection("faculties").document(f_id).set(
                    {
                        "faculty_id": f_id,
                        "name": f_name,
                        "department_id": "dept_ci_001",
                        "role": "faculty",
                        "status": "active",
                        "created_at": datetime.now(),
                    },
                    merge=True,
                )
                faculty_ids.append(f_id)

        alias_to_subject[alias] = sub_code
        alias_to_faculty[alias] = faculty_ids

    # 4. Clear existing slots for Section E
    slots_ref = db.collection("timetable_slots")
    existing_slots = slots_ref.where("section_id", "==", sec_id).stream()
    async for slot in existing_slots:
        await slots_ref.document(slot.id).delete()

    # 5. Populate new slots
    for day, aliases in schedule.items():
        for i, alias in enumerate(aliases):
            slot_num = str(i + 1)
            if alias in alias_to_subject:
                sub_id = alias_to_subject[alias]
                fac_ids = alias_to_faculty[alias]
                start_t, end_t = SLOT_TIMES[slot_num]

                slot_id = f"slot_{sec_id}_{day[:3].lower()}_{slot_num}"

                await slots_ref.document(slot_id).set(
                    {
                        "section_id": sec_id,
                        "classroom_id": room_id,
                        "day_of_week": day,
                        "slot_number": int(slot_num),
                        "start_time": start_t,
                        "end_time": end_t,
                        "subject_id": sub_id,
                        "faculty_ids": fac_ids,
                        "is_lab": False,
                        "created_at": datetime.now(),
                    }
                )

    print(f"✅ Section {sec_id} timetable flattened and synchronized.")


if __name__ == "__main__":
    asyncio.run(run())
