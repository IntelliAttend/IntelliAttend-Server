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

DATA_B = {
    "class_name": "III YEAR CSE AIML - B",
    "students": {
        "23N31A6667": {"student_name": "C Namish Sri Nikhilendra", "attendance_percentage": 93.0},
        "23N31A6668": {"student_name": "Ega. Beulah", "attendance_percentage": 77.9},
        "23N31A6669": {"student_name": "y.s.n.s.sri krishna", "attendance_percentage": 54.7},
        "23N31A6670": {
            "student_name": "Dasari Kaarthikeya chowdari",
            "attendance_percentage": 66.3,
        },
        "23N31A6671": {"student_name": "Devara Gurucharan", "attendance_percentage": 23.3},
        "23N31A6672": {"student_name": "Dhanavath Anjan kumar", "attendance_percentage": 30.2},
        "23N31A6673": {"student_name": "Donakonda Bhargavi", "attendance_percentage": 60.5},
        "23N31A6674": {"student_name": "Dontula sricharan", "attendance_percentage": 75.6},
        "23N31A6675": {"student_name": "Doodam Sai Prasanna", "attendance_percentage": 72.1},
        "23N31A6676": {"student_name": "Renuka laxmi", "attendance_percentage": 91.9},
        "23N31A6678": {"student_name": "DimPul Prasanna", "attendance_percentage": 55.8},
        "23N31A6679": {"student_name": "Vishnu Vardhan", "attendance_percentage": 70.9},
        "23N31A6680": {"student_name": "Eata Anjali", "attendance_percentage": 55.8},
        "23N31A6681": {"student_name": "Edara Harshitha", "attendance_percentage": 91.9},
        "23N31A6682": {"student_name": "Edigi Raghavendar goud", "attendance_percentage": 16.3},
        "23N31A6683": {"student_name": "Enge Pranavi", "attendance_percentage": 66.3},
        "23N31A6684": {"student_name": "EslamPur Nagesh", "attendance_percentage": 48.8},
        "23N31A6686": {"student_name": "Eslavath Shashikanth", "attendance_percentage": 41.9},
        "23N31A6687": {"student_name": "Ettadi Suma", "attendance_percentage": 62.8},
        "23N31A6688": {"student_name": "Gaddam Ankith", "attendance_percentage": 67.4},
        "23N31A6689": {"student_name": "Gaddam Harsha vardhan", "attendance_percentage": 51.2},
        "23N31A6690": {"student_name": "Gaddam ManirooP", "attendance_percentage": 54.7},
        "23N31A6692": {"student_name": "GadiParthi sravya", "attendance_percentage": 41.9},
        "23N31A6693": {"student_name": "Gaini Shirisha", "attendance_percentage": 84.9},
        "23N31A6694": {"student_name": "Gagan", "attendance_percentage": 93.0},
        "23N31A6695": {"student_name": "Gajula Amulya", "attendance_percentage": 70.9},
        "23N31A6696": {"student_name": "BHAGATH NANDA GOPAL", "attendance_percentage": 68.6},
        "23N31A6697": {"student_name": "G. Kamal", "attendance_percentage": 80.2},
        "23N31A6698": {"student_name": "Geedi Sai Vamshi Goud", "attendance_percentage": 79.1},
        "23N31A6699": {"student_name": "G.Tejvyas", "attendance_percentage": 59.3},
        "23N31A66A0": {"student_name": "Goli Ashrith", "attendance_percentage": 59.3},
        "23N31A66A1": {"student_name": "Golla Charan yadav", "attendance_percentage": 80.2},
        "23N31A66A2": {"student_name": "Golusula Nandini", "attendance_percentage": 87.2},
        "23N31A66A3": {"student_name": "Gondela Maneesh", "attendance_percentage": 65.1},
        "23N31A66A4": {"student_name": "Gorati Rajaram", "attendance_percentage": 46.5},
        "23N31A66A5": {"student_name": "Govindraj Mahanidhi", "attendance_percentage": 18.6},
        "23N31A66A6": {"student_name": "Gugulothu vishwateja", "attendance_percentage": 47.7},
        "23N31A66A7": {"student_name": "Srihitha", "attendance_percentage": 73.3},
        "23N31A66A8": {"student_name": "Gundamgari Harikiranreddy", "attendance_percentage": 64.0},
        "23N31A66A9": {"student_name": "Shiva Teja", "attendance_percentage": 77.9},
        "23N31A66B0": {"student_name": "Abhinav", "attendance_percentage": 69.8},
        "23N31A66B1": {"student_name": "gurram venkateshwarlu", "attendance_percentage": 67.4},
        "23N31A66B2": {"student_name": "Harish", "attendance_percentage": 59.3},
        "23N31A66B3": {"student_name": "Harshitha Gutha", "attendance_percentage": 36.0},
        "23N31A66B4": {"student_name": "Illingi Jayanth", "attendance_percentage": 69.8},
        "23N31A66B5": {"student_name": "shereesh", "attendance_percentage": 69.8},
        "23N31A66B6": {"student_name": "Jakkali Srishailam Yadav", "attendance_percentage": 77.9},
        "23N31A66B7": {"student_name": "Jala Kranthirmayee", "attendance_percentage": 59.3},
        "23N31A66B8": {"student_name": "Wasey", "attendance_percentage": 58.1},
        "23N31A66B9": {"student_name": "JaruPula Jeevana", "attendance_percentage": 48.8},
        "23N31A66C0": {"student_name": "Madhu Kiran", "attendance_percentage": 48.8},
        "23N31A66C1": {"student_name": "Jetta Sushmitha", "attendance_percentage": 77.9},
        "23N31A66C2": {"student_name": "Jonnala Thrisha", "attendance_percentage": 70.9},
        "23N31A66C3": {"student_name": "K A Sai Charan", "attendance_percentage": 62.8},
        "23N31A66C4": {"student_name": "K Rohit", "attendance_percentage": 62.8},
        "23N31A66C5": {"student_name": "K SUDHARSHAN", "attendance_percentage": 37.2},
        "23N31A66C6": {"student_name": "KadaPatri Akshara", "attendance_percentage": 89.5},
        "23N31A66C7": {"student_name": "Kadari Rishi Pritham", "attendance_percentage": 58.1},
        "23N31A66C8": {"student_name": "kadiyala yogendra balaji", "attendance_percentage": 62.8},
        "23N31A66C9": {"student_name": "kalidindi sai teja varma", "attendance_percentage": 68.6},
        "23N31A66D0": {"student_name": "kallem krishnateja", "attendance_percentage": 61.6},
        "23N31A66D1": {"student_name": "Kallem Praveen Kumar Reddy", "attendance_percentage": 52.3},
        "23N31A66D2": {"student_name": "Kamatam Rohit", "attendance_percentage": 91.9},
        "24N35A6607": {"student_name": "Athikam kaveri", "attendance_percentage": 61.6},
        "24N35A6609": {"student_name": "Buddolla Sarweshwar", "attendance_percentage": 55.8},
        "24N35A6610": {"student_name": "Tejaswi", "attendance_percentage": 69.8},
        "24N35A6611": {"student_name": "DumPali Shravani", "attendance_percentage": 72.1},
        "24N35A6612": {"student_name": "Edla saiganesh", "attendance_percentage": 57.0},
        "24N35A6613": {"student_name": "GanaPuram Sravan kumar", "attendance_percentage": 65.1},
    },
}


async def run():
    print("🚀 Starting data population for section ci_2025_b (CSE_AIML_B)...")

    section_id = "ci_2025_b"
    room_id = "room_4209"
    class_id = "4209"

    sections_coll = db.collection("sections")
    students_coll = db.collection("students")
    users_coll = db.collection("users")
    classrooms_coll = db.collection("classrooms")

    # 1. Create/Update Classroom 4209
    print(f"📦 Preparing classroom {room_id}...")
    await classrooms_coll.document(room_id).set(
        {
            "classroom_id": room_id,
            "room_number": "4209",
            "coordinates": {"latitude": 17.5568, "longitude": 78.5621},  # Slightly offset from 4208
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
            "section_name": "CSE_AIML_B",
            "department_id": "dept_ci_001",
            "year": 3,
            "semester": "II-Sem",
            "academic_year": "2025-26",
            "campus_id": "mrcet_main",
            "default_classroom_id": room_id,
            "enrollment_count_cached": len(DATA_B["students"]),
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
    print(f"👥 Processing {len(DATA_B['students'])} students...")

    for roll_number, info in DATA_B["students"].items():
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

    print("\n📊 Final Summary for Section B:")
    print(f"   Room Created: {room_id}")
    print(f"   Section Prepared: {section_id}")
    print(f"   Total Students Created/Updated: {created_count}")


if __name__ == "__main__":
    asyncio.run(run())
