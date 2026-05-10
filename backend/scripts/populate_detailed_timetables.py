import asyncio
import os
import sys
from datetime import datetime

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db

TIMETABLE_DATA = {
    "timetables": [
        {
            "class_metadata": {
                "section_id": "C",
                "academic_year": "2025-26",
                "internal_section_id": "ci_2025_c",
                "allocated_room_id": "4211",
                "class_in_charge": {
                    "faculty_name": "Mr. K. MAHESH BABU",
                    "contact_number": "9110390203",
                },
            },
            "course_allocations": [
                {
                    "subject_code": "R22A0513",
                    "subject_title": "FULL STACK DEVELOPMENT",
                    "schedule_alias": "FSD",
                    "faculty_name": "Mr. Md.AZHAR",
                    "contact_number": "9985575939",
                },
                {
                    "subject_code": "R22A0517",
                    "subject_title": "BIG DATA ANALYTICS",
                    "schedule_alias": "BDA",
                    "faculty_name": "K.Mahesh Babu",
                    "contact_number": "9110390203",
                },
                {
                    "subject_code": "R22A6604",
                    "subject_title": "KNOWLEDGEGE REASONING AND REPRESENTATION",
                    "schedule_alias": "KRR",
                    "faculty_name": "P SREEJA REDDY",
                    "contact_number": "7995336577",
                },
                {
                    "subject_code": "R22A6951",
                    "subject_title": "IOT &IT'S APPLICATIONS",
                    "schedule_alias": "IOTA",
                    "faculty_name": "Dr Arun Kumar",
                    "contact_number": "9849750794",
                },
                {
                    "subject_code": "R22A0519",
                    "subject_title": "SCRIPTING LANGUAGES",
                    "schedule_alias": "SL",
                    "faculty_name": "M Vinay",
                    "contact_number": "9676728217",
                },
                {
                    "subject_code": "R22A0085",
                    "subject_title": "PROFESSIONAL SKILL DEVELOPMENT-II",
                    "schedule_alias": "PSD",
                    "faculty_name": "H&S",
                    "contact_number": "",
                },
            ],
            "weekly_schedule": {
                "Monday": {"1": "SL", "2": "BDA", "3": "IOTA", "4": "FSD", "5": "SL", "6": "KRR"},
                "Tuesday": {"1": "BDA", "2": "KRR", "3": "FSD", "4": "SL", "5": "FSD", "6": "IOTA"},
                "Wednesday": {
                    "1": "IOTA",
                    "2": "SL",
                    "3": "KRR",
                    "4": "BDA",
                    "5": "KRR",
                    "6": "FSD",
                },
                "Thursday": {
                    "1": "FSD",
                    "2": "IOTA",
                    "3": "BDA",
                    "4": "KRR",
                    "5": "SL",
                    "6": "IOTA",
                },
                "Friday": {"1": "FSD", "2": "BDA", "3": "IOTA", "4": "KRR", "5": "BDA", "6": "SL"},
                "Saturday": {
                    "1": "KRR",
                    "2": "IOTA",
                    "3": "BDA",
                    "4": "SL",
                    "5": "FSD",
                    "6": "FSD",
                },
            },
        },
        {
            "class_metadata": {
                "section_id": "A",
                "academic_year": "2025-26",
                "internal_section_id": "ci_2025_a",
                "allocated_room_id": "4208",  # Using existing for A
                "class_in_charge": {"faculty_name": "MS. T ANUSHA", "contact_number": "9849031424"},
            },
            "course_allocations": [
                {
                    "subject_code": "R22A0513",
                    "subject_title": "FULL STACK DEVELOPMENT",
                    "schedule_alias": "FSD",
                    "faculty_name": "Mr.MD.AZHAR",
                    "contact_number": "9985575939",
                },
                {
                    "subject_code": "R22A0517",
                    "subject_title": "BIG DATA ANALYTICS",
                    "schedule_alias": "BDA",
                    "faculty_name": "DR GURUNADHAM",
                    "contact_number": "8247878349",
                },
                {
                    "subject_code": "R22A6604",
                    "subject_title": "KNOWLEDGEGE REASONING AND REPRESENTATION",
                    "schedule_alias": "KRR",
                    "faculty_name": "MS. T ANUSHA",
                    "contact_number": "9849031424",
                },
                {
                    "subject_code": "R22A6951",
                    "subject_title": "IOT &IT'S APPLICATIONS",
                    "schedule_alias": "IOTA",
                    "faculty_name": "Dr GOWRI SHANKAR RAO",
                    "contact_number": "8985392951",
                },
                {
                    "subject_code": "R22A0519",
                    "subject_title": "SCRIPTING LANGUAGES",
                    "schedule_alias": "SL",
                    "faculty_name": "MS. SK. MUBEEN TAJ",
                    "contact_number": "9100565687",
                },
                {
                    "subject_code": "R22A0085",
                    "subject_title": "PROFESSIONAL SKILL DEVELOPMENT-II",
                    "schedule_alias": "PDS",
                    "faculty_name": "H&S",
                    "contact_number": "",
                },
            ],
            "weekly_schedule": {
                "Monday": {"1": "BDA", "2": "SL", "3": "IOTA", "4": "KRR", "5": "FSD", "6": "BDA"},
                "Tuesday": {
                    "1": "IOTA",
                    "2": "SL",
                    "3": "KRR",
                    "4": "IOTA",
                    "5": "BDA",
                    "6": "FSD",
                },
                "Wednesday": {
                    "1": "FSD",
                    "2": "SL",
                    "3": "IOTA",
                    "4": "BDA",
                    "5": "KRR",
                    "6": "SL",
                },
                "Thursday": {
                    "1": "KRR",
                    "2": "SL",
                    "3": "FSD",
                    "4": "BDA",
                    "5": "FSD",
                    "6": "IOTA",
                },
                "Friday": {"1": "IOTA", "2": "KRR", "3": "SL", "4": "FSD", "5": "KRR", "6": "BDA"},
                "Saturday": {"1": "KRR", "2": "FSD", "3": "SL", "4": "KRR", "5": "BDA", "6": "PDS"},
            },
        },
        {
            "class_metadata": {
                "section_id": "D",
                "academic_year": "2025-26",
                "internal_section_id": "ci_2025_d",
                "allocated_room_id": "4212",  # Using 4212 for D
                "class_in_charge": {"faculty_name": "P.SWAPNA", "contact_number": "9494714451"},
            },
            "course_allocations": [
                {
                    "subject_code": "R22A0513",
                    "subject_title": "FULL STACK DEVELOPMENT",
                    "schedule_alias": "FSD",
                    "faculty_name": "M.VAMSI KRISHNA",
                    "contact_number": "9014258395",
                },
                {
                    "subject_code": "R22A0517",
                    "subject_title": "BIG DATA ANALYTICS",
                    "schedule_alias": "BDA",
                    "faculty_name": "Dr GURUNATHAM",
                    "contact_number": "8247878349",
                },
                {
                    "subject_code": "R22A6604",
                    "subject_title": "KNOWLEDGEGE REASONING AND REPRESENTATION",
                    "schedule_alias": "KRR",
                    "faculty_name": "P SREEJA REDDY",
                    "contact_number": "7995336577",
                },
                {
                    "subject_code": "R22A6951",
                    "subject_title": "IOT &IT'S APPLICATIONS",
                    "schedule_alias": "IOTA",
                    "faculty_name": "K Bhavana",
                    "contact_number": "9550542604",
                },
                {
                    "subject_code": "R22A0519",
                    "subject_title": "SCRIPTING LANGUAGES",
                    "schedule_alias": "SL",
                    "faculty_name": "Ms. PRIYA ANKIT",
                    "contact_number": "7757025318",
                },
                {
                    "subject_code": "R22A0085",
                    "subject_title": "PROFESSIONAL SKILL DEVELOPMENT-II",
                    "schedule_alias": "PSD",
                    "faculty_name": "H&S",
                    "contact_number": "",
                },
            ],
            "weekly_schedule": {
                "Monday": {"1": "IOTA", "2": "KRR", "3": "BDA", "4": "SL", "5": "KRR", "6": "FSD"},
                "Tuesday": {"1": "BDA", "2": "SL", "3": "IOTA", "4": "KRR", "5": "SL", "6": "FSD"},
                "Wednesday": {
                    "1": "FSD",
                    "2": "KRR",
                    "3": "SL",
                    "4": "BDA",
                    "5": "IOTA",
                    "6": "BDA",
                },
                "Thursday": {
                    "1": "KRR",
                    "2": "FSD",
                    "3": "IOTA",
                    "4": "FSD",
                    "5": "BDA",
                    "6": "SL",
                },
                "Friday": {"1": "SL", "2": "KRR", "3": "IOTA", "4": "BDA", "5": "FSD", "6": "IOTA"},
                "Saturday": {
                    "1": "FSD",
                    "2": "BDA",
                    "3": "KRR",
                    "4": "SL",
                    "5": "IOTA",
                    "6": "PSD",
                },
            },
        },
        {
            "class_metadata": {
                "section_id": "B",
                "academic_year": "2025-26",
                "internal_section_id": "ci_2025_b",
                "allocated_room_id": "4210",
                "class_in_charge": {
                    "faculty_name": "Ms. Sk. MUBEEN TAJ",
                    "contact_number": "9100565687",
                },
            },
            "course_allocations": [
                {
                    "subject_code": "R22A0513",
                    "subject_title": "FULL STACK DEVELOPMENT",
                    "schedule_alias": "FSD",
                    "faculty_name": "Ms. P SWAPNA",
                    "contact_number": "9494714451",
                },
                {
                    "subject_code": "R22A0517",
                    "subject_title": "BIG DATA ANALYTICS",
                    "schedule_alias": "BDA",
                    "faculty_name": "Dr. M GAYATRI",
                    "contact_number": "9293559948",
                },
                {
                    "subject_code": "R22A6604",
                    "subject_title": "KNOWLEDGEGE REASONING & REPRESENTATION",
                    "schedule_alias": "KRR",
                    "faculty_name": "MS. T ANUSHA",
                    "contact_number": "9849031424",
                },
                {
                    "subject_code": "R22A0519",
                    "subject_title": "SCRIPTING LANGUAGES",
                    "schedule_alias": "SL",
                    "faculty_name": "Ms. Sk. MUBEEN TAJ",
                    "contact_number": "9100565687",
                },
                {
                    "subject_code": "R22A6951",
                    "subject_title": "IOT &IT'S APPLICATIONS",
                    "schedule_alias": "IOTA",
                    "faculty_name": "Dr Arun Kumar",
                    "contact_number": "9849750794",
                },
                {
                    "subject_code": "R22A0085",
                    "subject_title": "PROFESSIONAL SKILL DEVELOPMENT-II",
                    "schedule_alias": "PSD",
                    "faculty_name": "H&S",
                    "contact_number": "",
                },
            ],
            "weekly_schedule": {
                "Monday": {"1": "FSD", "2": "IOTA", "3": "KRR", "4": "SL", "5": "IOTA", "6": "BDA"},
                "Tuesday": {"1": "KRR", "2": "FSD", "3": "BDA", "4": "IOTA", "5": "KRR", "6": "SL"},
                "Wednesday": {
                    "1": "SL",
                    "2": "KRR",
                    "3": "IOTA",
                    "4": "FSD",
                    "5": "SL",
                    "6": "BDA",
                },
                "Thursday": {
                    "1": "KRR",
                    "2": "FSD",
                    "3": "SL",
                    "4": "IOTA",
                    "5": "BDA",
                    "6": "FSD",
                },
                "Friday": {"1": "SL", "2": "KRR", "3": "BDA", "4": "IOTA", "5": "BDA", "6": "FSD"},
                "Saturday": {
                    "1": "FSD",
                    "2": "SL",
                    "3": "IOTA",
                    "4": "BDA",
                    "5": "KRR",
                    "6": "PSD",
                },
            },
        },
    ]
}

SLOT_TIMES = {
    "1": ("09:30", "10:30"),
    "2": ("10:30", "11:30"),
    "3": ("11:30", "12:30"),
    "4": ("13:30", "14:30"),
    "5": ("14:30", "15:30"),
    "6": ("15:30", "16:30"),
}


def slugify(text):
    return text.lower().replace(" ", "_").replace(".", "").replace("&", "and")


async def run():
    print("🚀 Starting Detailed Timetable Population...")

    for tt in TIMETABLE_DATA["timetables"]:
        meta = tt["class_metadata"]
        allocs = tt["course_allocations"]
        weekly = tt["weekly_schedule"]
        sec_id = meta["internal_section_id"]

        print(f"\nProcessing Section: {sec_id}")

        # 1. Update Faculty & Create ID mapping
        alias_to_subject = {}
        alias_to_faculty = {}

        for alloc in allocs:
            f_name = alloc["faculty_name"]
            f_id = f"faculty_{slugify(f_name)}"

            # Subject
            sub_id = alloc["subject_code"]
            await db.collection("subjects").document(sub_id).set(
                {
                    "subject_id": sub_id,
                    "subject_code": sub_id,
                    "subject_name": alloc["subject_title"],
                    "department_id": "dept_ci_001",
                    "academic_year": 3,
                    "created_at": datetime.now(),
                },
                merge=True,
            )

            # Faculty
            if f_name != "H&S":
                await db.collection("faculties").document(f_id).set(
                    {
                        "faculty_id": f_id,
                        "name": f_name,
                        "phone": alloc["contact_number"],
                        "department_id": "dept_ci_001",
                        "role": "faculty",
                        "status": "active",
                        "created_at": datetime.now(),
                    },
                    merge=True,
                )

            if alloc["schedule_alias"]:
                alias_to_subject[alloc["schedule_alias"]] = sub_id
                alias_to_faculty[alloc["schedule_alias"]] = f_id

        # 2. Update Section Meta
        cic = meta["class_in_charge"]
        cic_id = f"faculty_{slugify(cic['faculty_name'])}"
        room_id = f"room_{meta['allocated_room_id']}" if meta["allocated_room_id"] else None

        section_updates = {
            "class_teacher_id": cic_id,
            "class_teacher_name": cic["faculty_name"],
            "class_teacher_contact": cic["contact_number"],
        }
        if room_id:
            section_updates["default_classroom_id"] = room_id

        await db.collection("sections").document(sec_id).update(section_updates)

        # 3. Clear and Populate Timetable Slots
        # We delete by section_id (caution: this is a simple way, in production we might batch)
        existing_slots = db.collection("timetable_slots").where("section_id", "==", sec_id).stream()
        async for slot in existing_slots:
            await db.collection("timetable_slots").document(slot.id).delete()

        for day, slots in weekly.items():
            for slot_num, alias in slots.items():
                # Cleanup alias if needed (some had IOT & A)
                alias = "IOTA" if alias == "IOT & A" else alias
                alias = "PSD" if alias == "PDS" else alias

                if alias in alias_to_subject:
                    sub_id = alias_to_subject[alias]
                    fac_id = alias_to_faculty[alias]
                    start_t, end_t = SLOT_TIMES[slot_num]

                    slot_id = f"slot_{sec_id}_{day[:3].lower()}_{slot_num}"
                    await db.collection("timetable_slots").document(slot_id).set(
                        {
                            "section_id": sec_id,
                            "subject_id": sub_id,
                            "faculty_id": fac_id,
                            "classroom_id": room_id,
                            "day": day,
                            "slot_number": int(slot_num),
                            "start_time": start_t,
                            "end_time": end_t,
                            "is_lab": False,
                            "created_at": datetime.now(),
                        }
                    )

        print(f"✅ Finished Section {sec_id}")


if __name__ == "__main__":
    asyncio.run(run())
