import asyncio
import os
import sys
from datetime import datetime

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db

# Default password hash for new users
DEFAULT_PASSWORD_HASH = (
    "$pbkdf2-sha256$29000$hPA.h9D6XwthDME4B2CMcQ$8uW3IWq7N3BsPxtXXl9wZbRniweTR2i5NghWK/2JCfQ"
)

DATA_E = {
    "class_name": "III YEAR CSE AIML - E",
    "students": {
        "23N31A66T5": {"student_name": "SANGA KRITHIKA", "attendance_percentage": 64.0},
        "23N31A66T6": {"student_name": "SANGAALA KARTHIK REDDY", "attendance_percentage": 33.7},
        "23N31A66T7": {"student_name": "SANGOJU KATHYAYANI", "attendance_percentage": 66.3},
        "23N31A66T8": {"student_name": "SARAMPALLI RAJASHEKAR", "attendance_percentage": 90.7},
        "23N31A66T9": {"student_name": "SASHI REKHA MOHAPATRA", "attendance_percentage": 73.3},
        "23N31A66U0": {"student_name": "SHAIK MUZAMMIL", "attendance_percentage": 37.2},
        "23N31A66U1": {"student_name": "SHAHEEN BEGUM", "attendance_percentage": 64.0},
        "23N31A66U2": {"student_name": "SHAIK MUZAMMIL", "attendance_percentage": 16.3},
        "23N31A66U3": {"student_name": "SHAIK SAMEER", "attendance_percentage": 24.4},
        "23N31A66U4": {"student_name": "SHAIK NEEHA ANZUM", "attendance_percentage": 73.3},
        "23N31A66U5": {"student_name": "SHAIK SAMEER", "attendance_percentage": 58.1},
        "23N31A66U6": {"student_name": "SHERIKAR SHIVA KRISHNA", "attendance_percentage": 73.3},
        "23N31A66U7": {"student_name": "SIDDULURI SANTHOSH KUMAR", "attendance_percentage": 94.2},
        "23N31A66U8": {"student_name": "SOMAWAR TIYA REDDY", "attendance_percentage": 58.1},
        "23N31A66U9": {"student_name": "SUDDALA SANNIHITHA", "attendance_percentage": 64.0},
        "23N31A66V0": {"student_name": "SURAM VARSHA", "attendance_percentage": 61.6},
        "23N31A66V1": {"student_name": "TAKKAPPA AJAY", "attendance_percentage": 72.1},
        "23N31A66V2": {"student_name": "TALLURI SRINADH", "attendance_percentage": 61.6},
        "23N31A66V3": {"student_name": "TEKMUL GANESH GOUD", "attendance_percentage": 73.3},
        "23N31A66V4": {"student_name": "TEKUMURI NAVA JEEVAN PAUL", "attendance_percentage": 44.2},
        "23N31A66V5": {"student_name": "TERALA POOJITHA", "attendance_percentage": 61.6},
        "23N31A66V6": {"student_name": "THAKRE ASHUTOSH", "attendance_percentage": 43.0},
        "23N31A66V7": {"student_name": "THATHIREDDY KRISHNA REDDY", "attendance_percentage": 14.0},
        "23N31A66V8": {"student_name": "VANGAPALLY CHANDANA", "attendance_percentage": 31.4},
        "23N31A66V9": {"student_name": "TEJAVATH BHUVANA", "attendance_percentage": 8.1},
        "23N31A66W0": {"student_name": "THOTA MEGHANA", "attendance_percentage": 50.0},
        "23N31A66W1": {"student_name": "THUMMA RAKESH", "attendance_percentage": 53.5},
        "23N31A66W2": {"student_name": "TIPPIREDDY LOKANADH REDDY", "attendance_percentage": 48.8},
        "23N31A66W3": {"student_name": "TURAKA PRUDVI", "attendance_percentage": 37.2},
        "23N31A66W4": {"student_name": "UPPULETI SURENDRA", "attendance_percentage": 64.0},
        "23N31A66W5": {"student_name": "UTTAM CHARAN", "attendance_percentage": 73.3},
        "23N31A66W6": {"student_name": "VAKA HITAL REDDY", "attendance_percentage": 34.9},
        "23N31A66W7": {"student_name": "VANAPARTHI LAKSHMI KRISHNA", "attendance_percentage": 46.5},
        "23N31A66W8": {"student_name": "VANGALA DHARANI", "attendance_percentage": 61.6},
        "23N31A66W9": {"student_name": "VANTERU TANVI", "attendance_percentage": 73.3},
        "23N31A66X0": {"student_name": "VARDABOINA VETEESH", "attendance_percentage": 84.9},
        "23N31A66X1": {"student_name": "VASAM VARDHAN", "attendance_percentage": 45.3},
        "23N31A66X2": {
            "student_name": "VEMURI VENKATA SATHWIK KUMAR",
            "attendance_percentage": 52.3,
        },
        "23N31A66X3": {
            "student_name": "VENNA KASI VENKATA THARUN REDDY",
            "attendance_percentage": 23.3,
        },
        "23N31A66X4": {"student_name": "VIJAYANAGARAM RITHIKA", "attendance_percentage": 51.2},
        "23N31A66X5": {"student_name": "VINUKONDA HARSHAVARDHAN", "attendance_percentage": 46.5},
        "23N31A66X6": {"student_name": "VISLAVATH DIVYA", "attendance_percentage": 70.9},
        "23N31A66X7": {"student_name": "VODLAMODI MANISH KUMAR", "attendance_percentage": 68.6},
        "23N31A66X8": {"student_name": "YASEEN TABASSUM", "attendance_percentage": 61.6},
        "23N31A66X9": {"student_name": "YELLAVATHULA SRINIVASULU", "attendance_percentage": 29.1},
        "23N31A66Y0": {"student_name": "YERROLLA NANDHAKISHOR", "attendance_percentage": 91.9},
        "23N31A66Y1": {"student_name": "MITTAPALLY HASINI REDDY", "attendance_percentage": 64.0},
        "23N31A66Y2": {"student_name": "BOMMINENI SRI HARSHA", "attendance_percentage": 67.4},
        "23N31A66Y3": {"student_name": "DEVUNURI VARSHITHA", "attendance_percentage": 65.1},
        "23N31A66Y4": {"student_name": "SAGI MUKESH", "attendance_percentage": 48.8},
        "23N31A66Y5": {"student_name": "VENGALADAS BHANU PRASAD", "attendance_percentage": 91.9},
        "23N31A66Y6": {"student_name": "DOMALA NITHIN", "attendance_percentage": 9.3},
        "23N31A66Y7": {"student_name": "VEERLA SAI SHIVA", "attendance_percentage": 58.1},
        "23N31A66Y8": {"student_name": "PONEMONI BHARATH KUMAR", "attendance_percentage": 60.5},
        "23N31A66Y9": {"student_name": "GOLAMARU NAVEEN REDDY", "attendance_percentage": 40.7},
        "23N31A66Z0": {"student_name": "Y SAI DARSHIT", "attendance_percentage": 69.8},
        "23N31A66AA": {
            "student_name": "YARRAMRAJU KARTHIK RANGA RAJU",
            "attendance_percentage": 61.6,
        },
        "24N35A6626": {"student_name": "MURIKI ARAVIND KUMAR", "attendance_percentage": 72.1},
        "24N35A6627": {"student_name": "PERIKA SUMANTH", "attendance_percentage": 41.9},
        "24N35A6628": {"student_name": "SVIGNESH", "attendance_percentage": 57.0},
        "24N35A6629": {"student_name": "THANNIRU BALAJI", "attendance_percentage": 29.1},
        "24N35A6630": {"student_name": "THUMPURU JYOTHSNA", "attendance_percentage": 66.3},
        "24N35A6631": {"student_name": "UPPULA HASRITHA", "attendance_percentage": 68.6},
        "24N35A6632": {"student_name": "GOLLA SAI KUMAR", "attendance_percentage": 87.2},
    },
}


async def run():
    print("🚀 Starting data population for section ci_2025_e (CSE_AIML_E)...")

    section_id = "ci_2025_e"
    room_id = "room_4212"
    class_id = "4212"

    sections_coll = db.collection("sections")
    students_coll = db.collection("students")
    users_coll = db.collection("users")
    classrooms_coll = db.collection("classrooms")

    # 1. Create/Update Classroom 4212
    print(f"📦 Preparing classroom {room_id}...")
    await classrooms_coll.document(room_id).set(
        {
            "classroom_id": room_id,
            "room_number": "4212",
            "coordinates": {"latitude": 17.5571, "longitude": 78.5624},  # Slightly offset
            "capacity": 70,
            "smartboard_id": f"sb_{class_id}",
            "floor_id": "block4_floor2",
            "block_id": "block_4",
            "campus_id": "mrcet_main",
            "building": "Block 4",
            "created_at": datetime.now(),
        },
        merge=True,
    )

    # 2. Create/Update Section
    print(f"📂 Preparing section {section_id}...")
    section_doc = sections_coll.document(section_id)
    await section_doc.set(
        {
            "section_id": section_id,
            "section_name": "CSE_AIML_E",
            "department_id": "dept_ci_001",
            "year": 3,
            "semester": "II-Sem",
            "academic_year": "2025-26",
            "campus_id": "mrcet_main",
            "default_classroom_id": room_id,
            "enrollment_count_cached": len(DATA_E["students"]),
            "created_at": datetime.now(),
        },
        merge=True,
    )

    # Default values for students
    default_student_data = {
        "class_id": class_id,
        "department_id": "dept_ci_001",
        "semester": "II-Sem",
        "branch": "AIML",
        "academic_year": "2025-26",
        "year": 3,
        "section_id": section_id,
        "status": "active",
        "is_registered": False,
        "biometrics_enabled": False,
    }

    created_count = 0
    print(f"👥 Processing {len(DATA_E['students'])} students...")

    for roll_number, info in DATA_E["students"].items():
        # 3. Create/Update Student Record
        name = info["student_name"]
        attendance = float(info["attendance_percentage"])

        student_data = default_student_data.copy()
        student_data.update(
            {
                "roll_number": roll_number,
                "student_id": roll_number,
                "name": name,
                "email": f"{roll_number}@mrcet.ac.in",
                "attendance_percentage": attendance,
                "created_at": datetime.now(),
            }
        )
        await students_coll.document(roll_number).set(student_data)

        # 4. Create/Update User Record
        user_id = f"{roll_number}_user"
        user_data = {
            "id": user_id,
            "uid": user_id,
            "roll_number": roll_number,
            "email": f"{roll_number}@mrcet.ac.in",
            "role": "student",
            "password_hash": DEFAULT_PASSWORD_HASH,
            "created_at": datetime.now(),
        }
        await users_coll.document(user_id).set(user_data)

        created_count += 1
        if created_count % 20 == 0:
            print(f"   Processed {created_count} students...")

    print("\n📊 Final Summary for Section E:")
    print(f"   Room Created: {room_id}")
    print(f"   Section Prepared: {section_id}")
    print(f"   Total Students Created/Updated: {created_count}")


if __name__ == "__main__":
    asyncio.run(run())
