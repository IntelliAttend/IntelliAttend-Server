import os
import sys
from datetime import datetime

# Add backend to sys.path
sys.path.append(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

import firebase_admin
from firebase_admin import firestore


if not firebase_admin._apps:
    initialize_firebase()



def seed_real_workflow():
    print("🌱 Seeding Real Workflow Data...")

    # 1. Ensure Campus exists
    campus_id = "mrcet_main"
        {
            "campus_id": campus_id,
            "name": "Malla Reddy College of Engineering and Technology",
            "address": "Maisammaguda, Hyderabad",
            "city": "Hyderabad",
            "state": "Telangana",
            "country": "India",
            "timezone": "Asia/Kolkata",
            "geo_boundary": {
                "center_lat": 17.5563,
                "center_lng": 78.5616,
                "geo_fence_type": "circle",
                "radius_meters": 1000,
            },
        },
        merge=True,
    )

    # 2. Ensure Department exists
    dept_id = "dept_ci_001"
        {
            "department_id": dept_id,
            "campus_id": campus_id,
            "name": "Computational Intelligence",
            "code": "CI",
        },
        merge=True,
    )

    # 3. Ensure Classroom exists
    room_id = "room_4114"
        {
            "classroom_id": room_id,
            "room_number": "4114",
            "building": "CI Block",
            "campus_id": campus_id,
            "block_id": "ci_block",
            "floor_id": "1",
            "capacity": 60,
            "coordinates": {"latitude": 17.5565, "longitude": 78.5618},
            "devices": {
                "smartboard_id": "SB_4114",
                "wifi_router_id": "WIFI_4114",
                "bluetooth_beacon_id": "BLE_4114",
            },
        },
        merge=True,
    )

    # 4. Ensure Section exists
    section_id = "ci_2025_a"
        {
            "section_id": section_id,
            "department_id": dept_id,
            "campus_id": campus_id,
            "section_name": "A",
            "academic_year": "2025-26",
            "semester": "I-Sem",
            "year": 3,
            "default_classroom_id": room_id,
            "enrollment_count_cached": 60,
        },
        merge=True,
    )

    # 5. Ensure Subject exists
    subject_id = "R22A6602"
        {
            "subject_id": subject_id,
            "subject_name": "Machine Learning",
            "subject_code": subject_id,
            "department_id": dept_id,
            "credits": 3,
            "type": "Theory",
        },
        merge=True,
    )

    # 6. Ensure Faculty exists
    faculty_id = "faculty_kannaiah"
        {
            "faculty_id": faculty_id,
            "name": "Dr. Kannaiah",
            "email": "kannaiah@mrcet.ac.in",
            "department_id": dept_id,
            "role": "faculty",
            "status": "active",
        },
        merge=True,
    )

    # 7. Add Timetable Slot for TODAY (Sunday)
    # Today's day name
    today_day = datetime.now().strftime("%A")
    print(f"Adding slot for {today_day}...")

    # Clean up old slots for this section and day to avoid duplicates during testing
    # (Optional, but good for repeatability)

        {
            "section_id": section_id,
            "day": today_day,
            "slot_number": 1,
            "start_time": "08:00",
            "end_time": "20:00",  # Large window for testing
            "subject_id": subject_id,
            "faculty_id": faculty_id,
            "classroom_id": room_id,
            "is_break": False,
            "is_lab": False,
        }
    )

    # 8. Ensure Student exists
    student_id = "23N31A6645"
        {
            "student_id": student_id,
            "roll_number": student_id,
            "name": "Balaseetharamanjaneyulu",
            "email": "23n31a6645@mrcet.ac.in",
            "year": 3,
            "semester": "I-Sem",
            "academic_year": "2025-26",
            "branch": "CSE_AIML",
            "department_id": dept_id,
            "section_id": section_id,
            "class_id": room_id,
            "status": "active",
        },
        merge=True,
    )

    # 9. Ensure User exists
        {
            "uid": f"{student_id}_user",
            "email": "23n31a6645@mrcet.ac.in",
            "role": "student",
            "student_id": student_id,
        },
        merge=True,
    )

    print("✅ Real workflow data seeded successfully!")


if __name__ == "__main__":
    seed_real_workflow()
