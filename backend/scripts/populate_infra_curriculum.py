import asyncio
import os
import sys
from datetime import datetime

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db

ORG_DATA = {
    "infrastructure": {
        "block_id": "CSE_MAIN_BLOCK",
        "laboratories": [
            {"room_id": "1001", "room_type": "computer_lab", "is_active": True},
            {"room_id": "4002", "room_type": "computer_lab", "is_active": True},
            {"room_id": "4003", "room_type": "computer_lab", "is_active": True},
            {"room_id": "4005", "room_type": "computer_lab", "is_active": True},
            {"room_id": "4102", "room_type": "computer_lab", "is_active": True},
        ],
    },
    "curriculum": [
        {
            "course_code": "OS",
            "course_name": "Operating Systems",
            "academic_year": 2,
            "course_type": "laboratory",
        },
        {
            "course_code": "CPP",
            "course_name": "C++ Programming",
            "academic_year": 2,
            "course_type": "laboratory",
        },
        {
            "course_code": "FSD",
            "course_name": "Full Stack Development",
            "academic_year": 3,
            "course_type": "laboratory",
        },
        {
            "course_code": "BDA",
            "course_name": "Big Data Analytics",
            "academic_year": 3,
            "course_type": "laboratory",
        },
        {
            "course_code": "PSD",
            "course_name": "Professional Skill Development",
            "academic_year": 3,
            "course_type": "laboratory",
        },
    ],
    "schedules": [
        {
            "schedule_id": "SCH_3_FSD_A_FN",
            "academic_year": 3,
            "section_id": "A",
            "course_code": "FSD",
            "session_type": "forenoon",
            "allocated_room_id": "4002",
        },
        {
            "schedule_id": "SCH_3_BDA_A_AN",
            "academic_year": 3,
            "section_id": "A",
            "course_code": "BDA",
            "session_type": "afternoon",
            "allocated_room_id": "1001",
        },
        {
            "schedule_id": "SCH_2_OS_B_FN",
            "academic_year": 2,
            "section_id": "B",
            "course_code": "OS",
            "session_type": "forenoon",
            "allocated_room_id": "4003",
        },
    ],
}


async def run():
    print("🚀 Populating Infrastructure, Curriculum and Schedules...")

    # 1. Labs (Classrooms)
    for lab in ORG_DATA["infrastructure"]["laboratories"]:
        room_id = f"room_{lab['room_id']}"
        await db.collection("classrooms").document(room_id).set(
            {
                "classroom_id": room_id,
                "room_number": lab["room_id"],
                "room_type": lab["room_type"],
                "is_active": lab["is_active"],
                "block_id": ORG_DATA["infrastructure"]["block_id"],
                "building": "CSE Main Block",
                "campus_id": "mrcet_main",
                "capacity": 60,
                "coordinates": {"latitude": 17.5575, "longitude": 78.5630},  # Placeholder
                "smartboard_id": f"sb_{lab['room_id']}",
                "created_at": datetime.now(),
            },
            merge=True,
        )
        print(f"✅ Prepared Lab: {room_id}")

    # 2. Subjects (Curriculum)
    for subject in ORG_DATA["curriculum"]:
        await db.collection("subjects").document(subject["course_code"]).set(
            {
                "subject_id": subject["course_code"],
                "subject_code": subject["course_code"],
                "subject_name": subject["course_name"],
                "academic_year": subject["academic_year"],
                "type": "Laboratory",
                "department_id": "dept_ci_001",  # Assuming AIML for now
                "created_at": datetime.now(),
            },
            merge=True,
        )
        print(f"📚 Prepared Subject: {subject['course_code']}")

    # 3. Sections (Ensuring Year 2 exists)
    year_2_sections = ["A", "B"]
    for sec in year_2_sections:
        sec_id = f"ci_2026_{sec.lower()}"
        await db.collection("sections").document(sec_id).set(
            {
                "section_id": sec_id,
                "section_name": f"CSE_AIML_{sec}_Y2",
                "year": 2,
                "department_id": "dept_ci_001",
                "campus_id": "mrcet_main",
                "created_at": datetime.now(),
            },
            merge=True,
        )
        print(f"📂 Prepared Year 2 Section: {sec_id}")

    # 4. Schedules (Timetable Slots)
    # Mapping session types to times
    # Forenoon: 09:30 - 12:30
    # Afternoon: 13:30 - 16:30
    for sch in ORG_DATA["schedules"]:
        start_time = "09:30" if sch["session_type"] == "forenoon" else "13:30"
        end_time = "12:30" if sch["session_type"] == "forenoon" else "16:30"

        # Determine correct internal section_id
        if sch["academic_year"] == 3:
            internal_sec_id = f"ci_2025_{sch['section_id'].lower()}"
        else:
            internal_sec_id = f"ci_2026_{sch['section_id'].lower()}"

        slot_data = {
            "schedule_id": sch["schedule_id"],
            "section_id": internal_sec_id,
            "subject_id": sch["course_code"],
            "classroom_id": f"room_{sch['allocated_room_id']}",
            "start_time": start_time,
            "end_time": end_time,
            "day": "Monday",  # Defaulting to Monday for these lab sessions
            "is_lab": True,
            "slot_number": 1 if sch["session_type"] == "forenoon" else 5,
            "faculty_id": "faculty_tbd",
            "created_at": datetime.now(),
        }
        await db.collection("timetable_slots").document(sch["schedule_id"]).set(slot_data)
        print(f"🗓️ Prepared Schedule: {sch['schedule_id']} for {internal_sec_id}")


if __name__ == "__main__":
    asyncio.run(run())
