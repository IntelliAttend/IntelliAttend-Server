#!/usr/bin/env python3
"""
Seed script: CSE(AIML)-A, 2026-27, I-Sem Timetable
===================================================
Based on the department timetable image:
- Section: CSE(AIML)-A
- Room: 4210
- Academic Year: 2026-27
- Semester: I-Sem
- W.E.F: 06/07/2026

Creates: courses, faculty, section, timetable slots, students, enrollments.
Idempotent — safe to run multiple times.
"""

import asyncio
import os
import sys
from datetime import time, datetime, timezone

# Add backend to path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine, async_sessionmaker

# ─── Config ─────────────────────────────────────────────────────────────────

DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql+asyncpg://intelliattend:intelliattend_dev@localhost:5432/intelliattend_school"
)

INSTITUTION_ID = "mrcet_001"
DEPARTMENT_ID = "dept_ci_001"
SECTION_ID = "CSE-AIML-A_2026"
SECTION_NAME = "CSE_AIML_A"
ACADEMIC_YEAR = "2026-27"
SEMESTER = "I-Sem"
ROOM_ID = "room_4210"

# ─── Data ───────────────────────────────────────────────────────────────────

# Courses from the timetable
COURSES = [
    {"code": "AIML401", "name": "Deep Learning", "short_name": "DL", "credits": 4},
    {"code": "AIML402", "name": "Natural Language Processing", "short_name": "NLP", "credits": 4},
    {"code": "AIML403", "name": "Cyber Security Essentials", "short_name": "CSE", "credits": 3},
    {"code": "AIML404", "name": "Computer Vision", "short_name": "CV", "credits": 4},
    {"code": "AIML405", "name": "Cloud Computing", "short_name": "CC", "credits": 3},
    {"code": "AIML406", "name": "Natural Language Processing Lab", "short_name": "NLP Lab", "credits": 2},
    {"code": "AIML407", "name": "Projects Phase-I", "short_name": "Project", "credits": 2},
]

# Existing faculty (already in DB)
EXISTING_FACULTY = {
    "AIML401": "ms_sk_mubeen_taj@mrcet.ac.in",  # Deep Learning
    "AIML404": "ms_priya_ankit@mrcet.ac.in",     # Computer Vision
}

# New faculty to create
NEW_FACULTY = [
    {"id": "t_usharani@mrcet.ac.in", "name": "T. Usharani", "email": "t_usharani@mrcet.ac.in", "phone": "8309209062", "employee_id": "FAC001", "designation": "Assistant Professor"},
    {"id": "m_sai_krishna@mrcet.ac.in", "name": "M. Sai Krishna Murthy", "email": "m_sai_krishna@mrcet.ac.in", "phone": "9875763371", "employee_id": "FAC002", "designation": "Assistant Professor"},
    {"id": "sk_dilshad@mrcet.ac.in", "name": "Sk. Dilshad", "email": "sk_dilshad@mrcet.ac.in", "phone": "9963287643", "employee_id": "FAC003", "designation": "Assistant Professor"},
    {"id": "m_dilip@mrcet.ac.in", "name": "M. Dilip", "email": "m_dilip@mrcet.ac.in", "phone": "9290488499", "employee_id": "FAC004", "designation": "Assistant Professor"},
    {"id": "t_naveena@mrcet.ac.in", "name": "T. Naveena", "email": "t_naveena@mrcet.ac.in", "phone": "9154406333", "employee_id": "FAC005", "designation": "Assistant Professor"},
]

# Faculty assignment per course
FACULTY_MAP = {
    "AIML401": "ms_sk_mubeen_taj@mrcet.ac.in",   # DL - Sk. Mubeen Taj
    "AIML402": "t_usharani@mrcet.ac.in",          # NLP - T. Usharani
    "AIML403": "m_sai_krishna@mrcet.ac.in",       # CSE - M. Sai Krishna Murthy
    "AIML404": "ms_priya_ankit@mrcet.ac.in",      # CV - Priya Ankit
    "AIML405": "sk_dilshad@mrcet.ac.in",          # CC - Sk. Dilshad
    "AIML406": "t_usharani@mrcet.ac.in",          # NLP Lab - T. Usharani (primary)
    "AIML407": "t_naveena@mrcet.ac.in",           # Project - T. Naveena
}

# Students (roll numbers from image: 23N31A6601-666)
STUDENTS = [
    {"roll": "23N31A6601", "name": "Student 01"},
    {"roll": "23N31A6602", "name": "Student 02"},
    {"roll": "23N31A6603", "name": "Student 03"},
    {"roll": "23N31A6604", "name": "Student 04"},
    {"roll": "23N31A6605", "name": "Student 05"},
    {"roll": "23N31A6606", "name": "Student 06"},
]

# Period timings (day_of_week: 1=Mon, 6=Sat)
PERIODS = {
    "I":   (time(9, 30),  time(10, 20)),
    "II":  (time(10, 20), time(11, 10)),
    "III": (time(11, 20), time(12, 10)),
    "IV":  (time(12, 50), time(13, 50)),
    "V":   (time(13, 50), time(14, 50)),
    "VI":  (time(14, 50), time(15, 50)),
}

# Weekly timetable: day_of_week -> list of (period, course_code)
# None = free period, "BREAK" = break, "LUNCH" = lunch
TIMETABLE = {
    1: [  # Monday
        ("I",   "AIML401"),  # DL
        ("II",  "AIML403"),  # CSE
        ("III", "AIML404"),  # CV
        ("IV",  "AIML405"),  # CC
        ("V",   "AIML402"),  # NLP
        ("VI",  "AIML403"),  # CSE
    ],
    2: [  # Tuesday
        ("I",   "AIML402"),  # NLP
        ("II",  "AIML404"),  # CV
        ("III", "AIML405"),  # CC
        ("IV",  "AIML403"),  # CSE
        ("V",   "AIML401"),  # DL
        ("VI",  None),       # LIBRARY
    ],
    3: [  # Wednesday
        ("I",   "AIML405"),  # CC
        ("II",  "AIML402"),  # NLP
        ("III", "AIML401"),  # DL
        # IV-VI: Project Phase-I Lab (handled as lab block)
    ],
    4: [  # Thursday
        ("I",   "AIML405"),  # CC
        ("II",  "AIML403"),  # CSE
        ("III", "AIML404"),  # CV
        # IV-VI: NLP Lab (handled as lab block)
    ],
    5: [  # Friday
        ("I",   "AIML402"),  # NLP
        ("II",  "AIML401"),  # DL
        ("III", "AIML404"),  # CV
        # IV-VI: Project Phase-I Lab (handled as lab block)
    ],
    6: [  # Saturday
        ("I",   "AIML401"),  # DL
        ("II",  "AIML403"),  # CSE
        ("III", "AIML402"),  # NLP
        ("IV",  "AIML405"),  # CC
        ("V",   "AIML404"),  # CV
        ("VI",  None),       # TUTORIAL
    ],
}

# Lab blocks: (day, start_period, end_period, course_code)
LAB_BLOCKS = [
    (3, "III", "VI", "AIML407"),  # Wed: Project Phase-I Lab (III-VI, 11:20-15:50)
    (4, "IV",  "VI", "AIML406"),  # Thu: NLP Lab (IV-VI, 12:50-15:50)
    (5, "III", "VI", "AIML407"),  # Fri: Project Phase-I Lab (III-VI, 11:20-15:50)
]


# ─── Helpers ────────────────────────────────────────────────────────────────

async def table_exists(session: AsyncSession, table_name: str) -> bool:
    result = await session.execute(text(f"SELECT EXISTS (SELECT FROM information_schema.tables WHERE table_name = '{table_name}')"))
    return result.scalar()

async def count_rows(session: AsyncSession, table_name: str, **filters) -> int:
    where = " AND ".join(f"{k} = :{k}" for k in filters)
    sql = f"SELECT COUNT(*) FROM {table_name}"
    if where:
        sql += f" WHERE {where}"
    result = await session.execute(text(sql), filters)
    return result.scalar()

async def insert_user(session: AsyncSession, user_id: str, name: str, email: str, role: str, phone: str = None):
    exists = await count_rows(session, "users", id=user_id)
    if exists:
        print(f"  ⏭️  User {email} already exists")
        return
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    await session.execute(text("""
        INSERT INTO users (id, institution_id, email, role, name, phone, is_active, created_at, updated_at)
        VALUES (:id, :inst, :email, :role, :name, :phone, true, :now, :now)
    """), {"id": user_id, "inst": INSTITUTION_ID, "email": email, "role": role, "name": name, "phone": phone, "now": now})
    print(f"  ✅ Created user: {email}")

async def insert_faculty_profile(session: AsyncSession, user_id: str, employee_id: str, department_id: str, designation: str):
    exists = await count_rows(session, "faculty_profiles", user_id=user_id)
    if exists:
        print(f"  ⏭️  Faculty profile for {user_id} already exists")
        return
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    await session.execute(text("""
        INSERT INTO faculty_profiles (user_id, employee_id, department_id, designation, created_at, updated_at)
        VALUES (:uid, :eid, :did, :desig, :now, :now)
    """), {"uid": user_id, "eid": employee_id, "did": department_id, "desig": designation, "now": now})
    print(f"  ✅ Created faculty profile: {employee_id}")

async def insert_course(session: AsyncSession, code: str, name: str, short_name: str, credits: int):
    exists = await count_rows(session, "courses", code=code)
    if exists:
        print(f"  ⏭️  Course {code} already exists")
        return
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    await session.execute(text("""
        INSERT INTO courses (code, institution_id, name, short_name, department_id, credits, created_at, updated_at)
        VALUES (:code, :inst, :name, :short, :did, :credits, :now, :now)
    """), {"code": code, "inst": INSTITUTION_ID, "name": name, "short": short_name, "did": DEPARTMENT_ID, "credits": credits, "now": now})
    print(f"  ✅ Created course: {code} ({name})")

async def insert_section(session: AsyncSession):
    exists = await count_rows(session, "sections", id=SECTION_ID)
    if exists:
        print(f"  ⏭️  Section {SECTION_ID} already exists")
        return
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    await session.execute(text("""
        INSERT INTO sections (id, name, academic_year, semester, created_at, updated_at)
        VALUES (:id, :name, :ay, :sem, :now, :now)
    """), {"id": SECTION_ID, "name": SECTION_NAME, "ay": ACADEMIC_YEAR, "sem": SEMESTER, "now": now})
    print(f"  ✅ Created section: {SECTION_ID}")

async def insert_timetable_slot(session: AsyncSession, course_code: str, faculty_id: str, day_of_week: int, start_time: time, end_time: time, slot_type: str = "regular"):
    # Check for duplicate: same course + faculty + section + day + start_time
    result = await session.execute(text("""
        SELECT COUNT(*) FROM timetable_slots
        WHERE course_code = :cc AND faculty_id = :fid AND section_id = :sid
        AND day_of_week = :dow AND start_time = :st
    """), {"cc": course_code, "fid": faculty_id, "sid": SECTION_ID, "dow": day_of_week, "st": start_time})
    if result.scalar() > 0:
        return  # Skip duplicate
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    await session.execute(text("""
        INSERT INTO timetable_slots (course_code, faculty_id, section_id, room_id, slot_type, day_of_week, start_time, end_time, created_at, updated_at)
        VALUES (:cc, :fid, :sid, :rid, :st, :dow, :start, :end, :now, :now)
    """), {"cc": course_code, "fid": faculty_id, "sid": SECTION_ID, "rid": ROOM_ID, "st": slot_type, "dow": day_of_week, "start": start_time, "end": end_time, "now": now})

async def insert_student(session: AsyncSession, roll: str, name: str):
    user_id = f"{roll}@mrcet.edu"
    # Check if student exists by roll number
    result = await session.execute(text("SELECT user_id FROM student_profiles WHERE roll_number = :roll"), {"roll": roll})
    row = result.fetchone()
    if row:
        existing_uid = row[0]
        # Update section to new academic year
        await session.execute(text("""
            UPDATE student_profiles SET section_id = :sid, updated_at = :now WHERE roll_number = :roll
        """), {"sid": SECTION_ID, "now": datetime.now(timezone.utc).replace(tzinfo=None), "roll": roll})
        print(f"  ⏭️  Student {roll} exists — updated section to {SECTION_ID}")
        return existing_uid
    # Create new student
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    await session.execute(text("""
        INSERT INTO users (id, institution_id, email, role, name, is_active, created_at, updated_at)
        VALUES (:id, :inst, :email, 'student', :name, true, :now, :now)
    """), {"id": user_id, "inst": INSTITUTION_ID, "email": f"{roll}@mrcet.edu", "name": name, "now": now})
    await session.execute(text("""
        INSERT INTO student_profiles (user_id, roll_number, section_id, department_id, year, created_at, updated_at)
        VALUES (:uid, :roll, :sid, :did, 4, :now, :now)
    """), {"uid": user_id, "roll": roll, "sid": SECTION_ID, "did": DEPARTMENT_ID, "now": now})
    print(f"  ✅ Created student: {roll} ({name})")
    return user_id

async def insert_enrollment(session: AsyncSession, student_id: str, course_code: str):
    exists = await count_rows(session, "enrollments", student_id=student_id, course_code=course_code, section_id=SECTION_ID, academic_year=ACADEMIC_YEAR, semester=SEMESTER)
    if exists:
        return
    await session.execute(text("""
        INSERT INTO enrollments (student_id, course_code, section_id, academic_year, semester, status)
        VALUES (:sid, :cc, :sec, :ay, :sem, 'active')
    """), {"sid": student_id, "cc": course_code, "sec": SECTION_ID, "ay": ACADEMIC_YEAR, "sem": SEMESTER})


# ─── Main ───────────────────────────────────────────────────────────────────

async def seed():
    engine = create_async_engine(DATABASE_URL)
    async_session = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async with async_session() as session:
        print("\n" + "=" * 70)
        print("SEEDING: CSE(AIML)-A Timetable — 2026-27 I-Sem")
        print("=" * 70)

        # Step 1: Create new faculty
        print("\n👩‍🏫 [Step 1] Creating new faculty users...")
        for fac in NEW_FACULTY:
            await insert_user(session, fac["id"], fac["name"], fac["email"], "faculty", fac["phone"])
            await insert_faculty_profile(session, fac["id"], fac["employee_id"], DEPARTMENT_ID, fac["designation"])

        # Step 2: Create courses
        print("\n📚 [Step 2] Creating courses...")
        for course in COURSES:
            await insert_course(session, course["code"], course["name"], course["short_name"], course["credits"])

        # Step 3: Create section
        print("\n🏫 [Step 3] Creating section...")
        await insert_section(session)

        # Step 4: Create timetable slots
        print("\n📅 [Step 4] Creating timetable slots...")
        slot_count = 0

        # Theory slots
        for day_of_week, periods in TIMETABLE.items():
            for period_name, course_code in periods:
                if course_code is None:
                    continue  # Free period
                start, end = PERIODS[period_name]
                faculty_id = FACULTY_MAP[course_code]
                await insert_timetable_slot(session, course_code, faculty_id, day_of_week, start, end, "regular")
                slot_count += 1

        # Lab blocks
        for day, start_period, end_period, course_code in LAB_BLOCKS:
            _, start_time = PERIODS[start_period]
            end_time, _ = PERIODS[end_period]
            faculty_id = FACULTY_MAP[course_code]
            await insert_timetable_slot(session, course_code, faculty_id, day, start_time, end_time, "lab")
            slot_count += 1

        print(f"  📊 Total slots processed: {slot_count}")

        # Step 5: Create students
        print("\n👨‍🎓 [Step 5] Creating students...")
        student_ids = []
        for student in STUDENTS:
            uid = await insert_student(session, student["roll"], student["name"])
            student_ids.append(uid)

        # Step 6: Create enrollments
        print("\n📋 [Step 6] Creating enrollments...")
        enrollment_count = 0
        for student_id in student_ids:
            for course in COURSES:
                await insert_enrollment(session, student_id, course["code"])
                enrollment_count += 1
        print(f"  📊 Total enrollments: {enrollment_count}")

        # Commit
        await session.commit()
        print("\n" + "=" * 70)
        print("✅ SEED COMPLETE — All data committed")
        print("=" * 70)

        # Summary
        print(f"\n  Institution:  {INSTITUTION_ID}")
        print(f"  Department:   {DEPARTMENT_ID} (AIML)")
        print(f"  Section:      {SECTION_ID}")
        print(f"  Room:         {ROOM_ID}")
        print(f"  Academic Year: {ACADEMIC_YEAR}")
        print(f"  Semester:     {SEMESTER}")
        print(f"  Courses:      {len(COURSES)}")
        print(f"  Faculty:      {len(EXISTING_FACULTY) + len(NEW_FACULTY)}")
        print(f"  Students:     {len(STUDENTS)}")
        print(f"  Enrollments:  {enrollment_count}")
        print(f"  Timetable:    {slot_count} slots")
        print("=" * 70)

    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(seed())
