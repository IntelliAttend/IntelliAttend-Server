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

DATA_D = {
    "class_name": "III YEAR CSE AIML - D",
    "students": {
        "23N31A66K9": {"student_name": "MULGE ROHAN", "attendance_percentage": 82.6},
        "23N31A66L0": {"student_name": "MUMMADI PAVAN KUMAR", "attendance_percentage": 62.8},
        "23N31A66L1": {"student_name": "M.AKASH", "attendance_percentage": 40.7},
        "23N31A66L2": {"student_name": "MURIKIPUDI JOHNPAUL", "attendance_percentage": 67.4},
        "23N31A66L3": {"student_name": "MUSKU KHUSHI REDDY", "attendance_percentage": 64.0},
        "23N31A66L4": {"student_name": "N SHARAMANDA RAJU", "attendance_percentage": 61.6},
        "23N31A66L5": {"student_name": "NADENDLA RAKESH", "attendance_percentage": 57.0},
        "23N31A66L6": {
            "student_name": "NALLACHERUVU SAI SRI VAISHNAVI",
            "attendance_percentage": 70.9,
        },
        "23N31A66L7": {"student_name": "NALUVALA MAHENDER", "attendance_percentage": 46.5},
        "23N31A66L8": {"student_name": "NANAM SAMANTHA NATASHA", "attendance_percentage": 90.7},
        "23N31A66L9": {"student_name": "NANDINI BEHERA", "attendance_percentage": 90.7},
        "23N31A66M0": {"student_name": "NANDISHETTY DHEERAJ", "attendance_percentage": 65.1},
        "23N31A66M1": {"student_name": "NARVANENI VAMSI", "attendance_percentage": 57.0},
        "23N31A66M2": {"student_name": "NELLURI PRASANNA", "attendance_percentage": 82.6},
        "23N31A66M3": {"student_name": "NOMULA SETHU RAMAN", "attendance_percentage": 53.5},
        "23N31A66M4": {"student_name": "NUTENKI SAI KRISHNA", "attendance_percentage": 37.2},
        "23N31A66M5": {"student_name": "O.THRISHA", "attendance_percentage": 62.8},
        "23N31A66M6": {"student_name": "O.C.VATSALYAA", "attendance_percentage": 74.4},
        "23N31A66M7": {"student_name": "O.MEGHANA REDDY", "attendance_percentage": 51.2},
        "23N31A66M8": {"student_name": "P. NAVYASRI", "attendance_percentage": 72.1},
        "23N31A66M9": {"student_name": "PACHARAPALLI ANUPAMA", "attendance_percentage": 81.4},
        "23N31A66N0": {"student_name": "P.RUTHWIK", "attendance_percentage": 29.1},
        "23N31A66N1": {"student_name": "PALA SAI KEERTHANA", "attendance_percentage": 67.4},
        "23N31A66N2": {"student_name": "PALATA NITHYA", "attendance_percentage": 44.2},
        "23N31A66N3": {"student_name": "PALIVELA MANASWITHA", "attendance_percentage": 64.0},
        "23N31A66N4": {
            "student_name": "PALLAMKURTHI SIVA GANGA DURGARAO",
            "attendance_percentage": 51.2,
        },
        "23N31A66N5": {"student_name": "PALLAPU AKHILA", "attendance_percentage": 72.1},
        "23N31A66N6": {"student_name": "P.YASHWANTHA", "attendance_percentage": 61.6},
        "23N31A66N7": {"student_name": "PALUSA HARSHITHA", "attendance_percentage": 39.5},
        "23N31A66N8": {"student_name": "PALUSA POOJITHA", "attendance_percentage": 20.9},
        "23N31A66N9": {"student_name": "PANCHAGNULA SATWIK", "attendance_percentage": 83.7},
        "23N31A66P0": {"student_name": "PANJAGALA KEERTHI", "attendance_percentage": 46.5},
        "23N31A66P1": {"student_name": "PAPAIGARI SAHASRA REDDY", "attendance_percentage": 76.7},
        "23N31A66P2": {"student_name": "PARIGI SAI CHAITHANYA", "attendance_percentage": 72.1},
        "23N31A66P3": {"student_name": "PARIKIRALA MANOJ", "attendance_percentage": 31.4},
        "23N31A66P4": {"student_name": "PASUPUNUTI VIVEK", "attendance_percentage": 34.9},
        "23N31A66P5": {"student_name": "PATHLAVATH PREMKUMAR", "attendance_percentage": 57.0},
        "23N31A66P6": {"student_name": "PEDASINGU SAI PRANEETH", "attendance_percentage": 79.1},
        "23N31A66P7": {"student_name": "PEDDI RAVALI", "attendance_percentage": 82.6},
        "23N31A66P8": {"student_name": "PEMBARTHI PRANAY", "attendance_percentage": 88.4},
        "23N31A66P9": {"student_name": "PENDEM VENKATESH GOUD", "attendance_percentage": 62.8},
        "23N31A66Q0": {"student_name": "DUDEKULA APSANA", "attendance_percentage": 74.4},
        "23N31A66Q1": {"student_name": "POLURU ADITHYA", "attendance_percentage": 81.4},
        "23N31A66Q2": {"student_name": "PONNALA VYDEHI", "attendance_percentage": 62.8},
        "23N31A66Q3": {
            "student_name": "PONNURU HEMANTH SIVA SAI DUTT",
            "attendance_percentage": 57.0,
        },
        "23N31A66Q4": {"student_name": "P.CHARAN", "attendance_percentage": 32.6},
        "23N31A66Q5": {"student_name": "P.AKASH", "attendance_percentage": 14.0},
        "23N31A66Q6": {"student_name": "PUJARI.LAXMINARAYAN", "attendance_percentage": 51.2},
        "23N31A66Q7": {"student_name": "Jaruuu", "attendance_percentage": 60.5},
        "23N31A66Q8": {"student_name": "PULUGAM MADHAN", "attendance_percentage": 64.0},
        "23N31A66Q9": {"student_name": "PUSALAPATI HEMANTH", "attendance_percentage": 75.6},
        "23N31A66R1": {"student_name": "RACHAKONDA KAVYASRI", "attendance_percentage": 80.2},
        "23N31A66R2": {"student_name": "RAMAVATH ANJALI", "attendance_percentage": 62.8},
        "23N31A66R3": {"student_name": "RAMAVATH RAHUL", "attendance_percentage": 46.5},
        "23N31A66R4": {"student_name": "RAMAVATH SAI KIRAN NAIK", "attendance_percentage": 46.5},
        "23N31A66R5": {"student_name": "RAMAVATH SIVA NAYAK", "attendance_percentage": 46.5},
        "23N31A66R6": {"student_name": "RAMBHA MANIKANTA", "attendance_percentage": 67.4},
        "23N31A66R7": {"student_name": "R.TARUNRAJ", "attendance_percentage": 67.4},
        "23N31A66R8": {"student_name": "RATHIKINDI VINAY KUMAR", "attendance_percentage": 57.0},
        "23N31A66T0": {"student_name": "RAVULA MYTHRI", "attendance_percentage": 67.4},
        "23N31A66T1": {"student_name": "ROYYALA KARTHIK", "attendance_percentage": 81.4},
        "23N31A66T2": {"student_name": "SABBANI LIKITHA", "attendance_percentage": 81.4},
        "23N31A66T3": {"student_name": "MADIVADA SAI SUJAN", "attendance_percentage": 76.7},
        "23N31A66T4": {"student_name": "SANDA MURALIDHARAN", "attendance_percentage": 66.3},
        "24N35A6620": {"student_name": "KANNAM LOKESH", "attendance_percentage": 60.5},
        "24N35A6621": {"student_name": "MAHAMMAD AFEEF ALI", "attendance_percentage": 67.4},
        "24N35A6622": {"student_name": "MD ADHIL", "attendance_percentage": 58.1},
        "24N35A6623": {"student_name": "MD.SHOEB ADEEM", "attendance_percentage": 59.3},
        "24N35A6624": {"student_name": "MOHAMMED SAFEER UDDIN", "attendance_percentage": 55.8},
        "24N35A6625": {"student_name": "MOHAMMED KALEEMULLA", "attendance_percentage": 44.2},
    },
}


async def run():
    print("🚀 Starting data population for section ci_2025_d (CSE_AIML_D)...")

    section_id = "ci_2025_d"
    room_id = "room_4211"
    class_id = "4211"

    sections_coll = db.collection("sections")
    students_coll = db.collection("students")
    users_coll = db.collection("users")
    classrooms_coll = db.collection("classrooms")

    # 1. Create/Update Classroom 4211
    print(f"📦 Preparing classroom {room_id}...")
    await classrooms_coll.document(room_id).set(
        {
            "classroom_id": room_id,
            "room_number": "4211",
            "coordinates": {"latitude": 17.5570, "longitude": 78.5623},  # Slightly offset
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
            "section_name": "CSE_AIML_D",
            "department_id": "dept_ci_001",
            "year": 3,
            "semester": "II-Sem",
            "academic_year": "2025-26",
            "campus_id": "mrcet_main",
            "default_classroom_id": room_id,
            "enrollment_count_cached": len(DATA_D["students"]),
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
    print(f"👥 Processing {len(DATA_D['students'])} students...")

    for roll_number, info in DATA_D["students"].items():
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

    print("\n📊 Final Summary for Section D:")
    print(f"   Room Created: {room_id}")
    print(f"   Section Prepared: {section_id}")
    print(f"   Total Students Created/Updated: {created_count}")


if __name__ == "__main__":
    asyncio.run(run())
