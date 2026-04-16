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

DATA_C = {
    "class_name": "III YEAR CSE AIML - C",
    "students": {
        "23N31A66D3": {"student_name": "Kamble Rohith", "attendance_percentage": 54.7},
        "23N31A66D4": {"student_name": "Kamireddy ramudu", "attendance_percentage": 40.7},
        "23N31A66D5": {"student_name": "KANDI AAGNESH", "attendance_percentage": 54.7},
        "23N31A66D6": {"student_name": "KANIGANTI PRANEETH VARMA", "attendance_percentage": 62.8},
        "23N31A66D7": {"student_name": "KARNEKOTA NAGEKARI SAITEJA", "attendance_percentage": 83.7},
        "23N31A66D8": {"student_name": "KASU KARNAKAR", "attendance_percentage": 45.3},
        "23N31A66D9": {"student_name": "Katravath bharath", "attendance_percentage": 74.4},
        "23N31A66E0": {"student_name": "KEMSHETTY MAHESH", "attendance_percentage": 7.0},
        "23N31A66E1": {"student_name": "Kethineni venkat bhargav", "attendance_percentage": 79.1},
        "23N31A66E2": {"student_name": "KODAPARTHI VAMSHI KRISHNA", "attendance_percentage": 69.8},
        "23N31A66E3": {"student_name": "KODI DEVIKA", "attendance_percentage": 65.1},
        "23N31A66E4": {"student_name": "KODI SHASHANK", "attendance_percentage": 52.3},
        "23N31A66E5": {"student_name": "Padamata Jyothi SwarooP", "attendance_percentage": 81.4},
        "23N31A66E6": {"student_name": "kolleti tharun", "attendance_percentage": 25.6},
        "23N31A66E7": {"student_name": "kolli Nitish Reddy", "attendance_percentage": 76.7},
        "23N31A66E8": {"student_name": "KOMURAVELLY VARUN", "attendance_percentage": 66.3},
        "23N31A66E9": {"student_name": "Konchada Gowthami", "attendance_percentage": 74.4},
        "23N31A66F0": {"student_name": "KondaPelli sanath", "attendance_percentage": 43.0},
        "23N31A66F1": {"student_name": "Kotte vinod kumar", "attendance_percentage": 73.3},
        "23N31A66F2": {"student_name": "KOYYADA HARSHA", "attendance_percentage": 55.8},
        "23N31A66F3": {"student_name": "KUDHIRE THIRUPATHI", "attendance_percentage": 73.3},
        "23N31A66F4": {"student_name": "Kuleru Vaishnavi", "attendance_percentage": 58.1},
        "23N31A66F5": {"student_name": "KUMMARA UDAYSAI", "attendance_percentage": 36.0},
        "23N31A66F6": {"student_name": "KUMMARI NIKHIL", "attendance_percentage": 41.9},
        "23N31A66F7": {"student_name": "KuraPati DeePika", "attendance_percentage": 79.1},
        "23N31A66F8": {"student_name": "KURRA SAIGANESH", "attendance_percentage": 76.7},
        "23N31A66F9": {"student_name": "Kuruba vamsi", "attendance_percentage": 59.3},
        "23N31A66G0": {
            "student_name": "Kyasaram Sai Praneeth Reddy",
            "attendance_percentage": 74.4,
        },
        "23N31A66G1": {"student_name": "Kyatham Harikrishna", "attendance_percentage": 79.1},
        "23N31A66G2": {"student_name": "Muzammil", "attendance_percentage": 61.6},
        "23N31A66G3": {"student_name": "M.Ratna Sai Vayuz", "attendance_percentage": 83.7},
        "23N31A66G4": {"student_name": "Manda Venu", "attendance_percentage": 72.1},
        "23N31A66G5": {
            "student_name": "MANDADAPU BHUVANESHWAR REDDY",
            "attendance_percentage": 76.7,
        },
        "23N31A66G6": {"student_name": "Mangali Bhaskar", "attendance_percentage": 81.4},
        "23N31A66G7": {"student_name": "Mangali Naveen", "attendance_percentage": 72.1},
        "23N31A66G8": {"student_name": "Mantri PradeePkumar", "attendance_percentage": 83.7},
        "23N31A66G9": {"student_name": "MANTUR SAI POOJITHA", "attendance_percentage": 74.4},
        "23N31A66H0": {"student_name": "MANUSALA UMESH", "attendance_percentage": 53.5},
        "23N31A66H1": {"student_name": "MARAM MARUTHI CHETHAN", "attendance_percentage": 83.7},
        "23N31A66H2": {"student_name": "Marelli Sanjay", "attendance_percentage": 57.0},
        "23N31A66H3": {"student_name": "Margadi AParna", "attendance_percentage": 72.1},
        "23N31A66H4": {"student_name": "Marikindi Akshay Kumar", "attendance_percentage": 52.3},
        "23N31A66H5": {"student_name": "RAMINI SIRI GAYATHRI", "attendance_percentage": 77.9},
        "23N31A66H6": {"student_name": "MasanPalli Swathi", "attendance_percentage": 76.7},
        "23N31A66H7": {"student_name": "Mohd Abraar", "attendance_percentage": 83.7},
        "23N31A66H8": {"student_name": "md irfan Pasha", "attendance_percentage": 76.7},
        "23N31A66H9": {"student_name": "MD MUSTHAFA", "attendance_percentage": 76.7},
        "23N31A66J0": {"student_name": "Meriga catheryn", "attendance_percentage": 59.3},
        "23N31A66J1": {"student_name": "Nandigama Gurunadha Chary", "attendance_percentage": 32.6},
        "23N31A66J3": {"student_name": "MOHAMMAD SOHAIL", "attendance_percentage": 70.9},
        "23N31A66J4": {"student_name": "MOHAMMED ABDUL MAAZ", "attendance_percentage": 7.0},
        "23N31A66J5": {"student_name": "Mohammed Adnan", "attendance_percentage": 76.7},
        "23N31A66J6": {"student_name": "MOHAMMED FARDEEN", "attendance_percentage": 73.3},
        "23N31A66J7": {"student_name": "MOHAMMED IMTIYAZ", "attendance_percentage": 67.4},
        "23N31A66J8": {"student_name": "Mohammed Muzammil", "attendance_percentage": 59.3},
        "23N31A66J9": {"student_name": "MOHAMMED SAMEER", "attendance_percentage": 43.0},
        "23N31A66K0": {"student_name": "Moluguri Shalini", "attendance_percentage": 61.6},
        "23N31A66K1": {"student_name": "MORASA GURU SANDEEP", "attendance_percentage": 75.6},
        "23N31A66K2": {"student_name": "MUDAVATH RAKESH", "attendance_percentage": 40.7},
        "23N31A66K3": {
            "student_name": "MUDDADA GOWTHAM SWAMY NAIDU",
            "attendance_percentage": 45.3,
        },
        "23N31A66K4": {"student_name": "Nikhil", "attendance_percentage": 79.1},
        "23N31A66K5": {"student_name": "MUDU SAI", "attendance_percentage": 39.5},
        "23N31A66K6": {"student_name": "Mukka Daksh", "attendance_percentage": 34.9},
        "23N31A66K7": {"student_name": "Mukkara sai charan Reddy", "attendance_percentage": 68.6},
        "23N31A66K8": {"student_name": "MULAMALLA SIRI REDDY", "attendance_percentage": 74.4},
        "24N35A6615": {"student_name": "Hanumakonda Madhuri", "attendance_percentage": 65.1},
        "24N35A6616": {"student_name": "K.Narender", "attendance_percentage": 72.1},
        "24N35A6617": {"student_name": "Kamgar Harisha", "attendance_percentage": 76.7},
        "24N35A6618": {"student_name": "Kandanelly SaiPavan", "attendance_percentage": 73.3},
        "24N35A6619": {"student_name": "KANKANALA AKSHAY", "attendance_percentage": 77.9},
    },
}


async def run():
    print("🚀 Starting data population for section ci_2025_c (CSE_AIML_C)...")

    section_id = "ci_2025_c"
    room_id = "room_4210"
    class_id = "4210"

    sections_coll = db.collection("sections")
    students_coll = db.collection("students")
    users_coll = db.collection("users")
    classrooms_coll = db.collection("classrooms")

    # 1. Create/Update Classroom 4210
    print(f"📦 Preparing classroom {room_id}...")
    await classrooms_coll.document(room_id).set(
        {
            "classroom_id": room_id,
            "room_number": "4210",
            "coordinates": {"latitude": 17.5569, "longitude": 78.5622},  # Slightly offset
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
            "section_name": "CSE_AIML_C",
            "department_id": "dept_ci_001",
            "year": 3,
            "semester": "II-Sem",
            "academic_year": "2025-26",
            "campus_id": "mrcet_main",
            "default_classroom_id": room_id,
            "enrollment_count_cached": len(DATA_C["students"]),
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
    print(f"👥 Processing {len(DATA_C['students'])} students...")

    for roll_number, info in DATA_C["students"].items():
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

    print("\n📊 Final Summary for Section C:")
    print(f"   Room Created: {room_id}")
    print(f"   Section Prepared: {section_id}")
    print(f"   Total Students Created/Updated: {created_count}")


if __name__ == "__main__":
    asyncio.run(run())
