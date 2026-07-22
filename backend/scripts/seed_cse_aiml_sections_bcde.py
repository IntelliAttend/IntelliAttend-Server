#!/usr/bin/env python3
"""
Seed script: CSE(AIML) Sections B, C, D, E — 2026-27, I-Sem Timetable
=======================================================================
Based on the official department timetable images (W.E.F 06/07/2026).

Sections and Rooms:
  - CSE(AIML)-B → Room 4211
  - CSE(AIML)-C → Room 4113
  - CSE(AIML)-D → Room 4214
  - CSE(AIML)-E → Room 4215

Creates/updates:
  1. Faculty users & profiles
  2. Sections (B, C, D, E)
  3. Room 4113 (if not existing)
  4. Timetable slots (unique per section, NOT cloned from A)
  5. Student → Section mapping (roll number ranges from mentor's list)
  6. Enrollments (student × course per section)
  7. Faculty allocations (faculty × course × section)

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

INSTITUTION_ID = "mrcet"
DEPARTMENT_ID = "dept_ci_001"
ACADEMIC_YEAR = "2026-27"
SEMESTER = "I-Sem"

# ─── Section Definitions ────────────────────────────────────────────────────

SECTIONS = {
    "B": {"id": "CSE-AIML-B_2026", "name": "CSE_AIML_B", "room_id": "room_4211"},
    "C": {"id": "CSE-AIML-C_2026", "name": "CSE_AIML_C", "room_id": "room_4113"},
    "D": {"id": "CSE-AIML-D_2026", "name": "CSE_AIML_D", "room_id": "room_4214"},
    "E": {"id": "CSE-AIML-E_2026", "name": "CSE_AIML_E", "room_id": "room_4215"},
}

# ─── Course Codes (shared across all sections, already seeded from Section A)
COURSES = {
    "DL":      "AIML401",
    "NLP":     "AIML402",
    "CSE":     "AIML403",
    "CV":      "AIML404",
    "CC":      "AIML405",
    "NLP Lab": "AIML406",
    "Project": "AIML407",
}

# ─── Period Timings ─────────────────────────────────────────────────────────

PERIODS = {
    "I":   (time(9, 30),  time(10, 20)),
    "II":  (time(10, 20), time(11, 10)),
    "III": (time(11, 20), time(12, 10)),
    "IV":  (time(12, 50), time(13, 50)),
    "V":   (time(13, 50), time(14, 50)),
    "VI":  (time(14, 50), time(15, 50)),
}

# ─── Faculty Registry ──────────────────────────────────────────────────────
# All faculty who teach across sections B-E. Some already exist from Section A seeding.
# The script will create them only if they don't exist (idempotent).

ALL_FACULTY = [
    # Already existing from Section A seeding:
    {"id": "ms_sk_mubeen_taj@mrcet.ac.in", "name": "SK. Mubeen Taj",         "email": "ms_sk_mubeen_taj@mrcet.ac.in", "phone": "8919821862", "employee_id": "FAC_MUBEEN",    "designation": "Assistant Professor"},
    {"id": "t_usharani@mrcet.ac.in",       "name": "T. Usharani",            "email": "t_usharani@mrcet.ac.in",       "phone": "8309209062", "employee_id": "FAC001",         "designation": "Assistant Professor"},
    {"id": "m_sai_krishna@mrcet.ac.in",    "name": "M. Sai Krishna Murthy",  "email": "m_sai_krishna@mrcet.ac.in",    "phone": "9875763371", "employee_id": "FAC002",         "designation": "Assistant Professor"},
    {"id": "sk_dilshad@mrcet.ac.in",       "name": "Sk. Dilshad",            "email": "sk_dilshad@mrcet.ac.in",       "phone": "9963287643", "employee_id": "FAC003",         "designation": "Assistant Professor"},
    {"id": "ms_priya_ankit@mrcet.ac.in",   "name": "G. Priya Aniket",        "email": "ms_priya_ankit@mrcet.ac.in",   "phone": "7757025318", "employee_id": "FAC_PRIYA",      "designation": "Assistant Professor"},
    {"id": "m_dilip@mrcet.ac.in",          "name": "M. Dilip",               "email": "m_dilip@mrcet.ac.in",          "phone": "9290488499", "employee_id": "FAC004",         "designation": "Assistant Professor"},
    {"id": "t_naveena@mrcet.ac.in",        "name": "T. Naveena",             "email": "t_naveena@mrcet.ac.in",        "phone": "9154406333", "employee_id": "FAC005",         "designation": "Assistant Professor"},
    # New faculty for sections B-E:
    {"id": "y_kalyani@mrcet.ac.in",        "name": "Y. Kalyani",             "email": "y_kalyani@mrcet.ac.in",        "phone": "9398410685", "employee_id": "FAC006",         "designation": "Assistant Professor"},
    {"id": "k_basheebarani@mrcet.ac.in",   "name": "K. Basheebarani",        "email": "k_basheebarani@mrcet.ac.in",   "phone": "7702691168", "employee_id": "FAC007",         "designation": "Assistant Professor"},
    {"id": "m_aruna@mrcet.ac.in",          "name": "M. Aruna",               "email": "m_aruna@mrcet.ac.in",          "phone": "8688780139", "employee_id": "FAC008",         "designation": "Assistant Professor"},
    {"id": "s_shekar@mrcet.ac.in",         "name": "S. Shekar",              "email": "s_shekar@mrcet.ac.in",         "phone": "8885643055", "employee_id": "FAC009",         "designation": "Assistant Professor"},
    {"id": "a_suresh@mrcet.ac.in",         "name": "A. Suresh",              "email": "a_suresh@mrcet.ac.in",         "phone": "8500971119", "employee_id": "FAC010",         "designation": "Assistant Professor"},
]

# ─── Per-Section Faculty Mapping ────────────────────────────────────────────
# Maps course short_name → faculty_id for each section

FACULTY_MAP = {
    "B": {
        "DL":      "ms_sk_mubeen_taj@mrcet.ac.in",
        "NLP":     "k_basheebarani@mrcet.ac.in",
        "CSE":     "m_sai_krishna@mrcet.ac.in",
        "CV":      "ms_priya_ankit@mrcet.ac.in",
        "CC":      "sk_dilshad@mrcet.ac.in",
        "NLP Lab": "k_basheebarani@mrcet.ac.in",   # Primary: K. Basheebarani + M. Dilip
        "Project": "s_shekar@mrcet.ac.in",
    },
    "C": {
        "DL":      "y_kalyani@mrcet.ac.in",
        "NLP":     "k_basheebarani@mrcet.ac.in",
        "CSE":     "m_aruna@mrcet.ac.in",
        "CV":      "ms_priya_ankit@mrcet.ac.in",
        "CC":      "sk_dilshad@mrcet.ac.in",
        "NLP Lab": "k_basheebarani@mrcet.ac.in",   # Primary: K. Basheebarani + Sk. Dilshad
        "Project": "s_shekar@mrcet.ac.in",
    },
    "D": {
        "DL":      "y_kalyani@mrcet.ac.in",
        "NLP":     "k_basheebarani@mrcet.ac.in",
        "CSE":     "m_sai_krishna@mrcet.ac.in",
        "CV":      "ms_priya_ankit@mrcet.ac.in",
        "CC":      "sk_dilshad@mrcet.ac.in",
        "NLP Lab": "k_basheebarani@mrcet.ac.in",   # Primary: K. Basheebarani + M. Dilip
        "Project": "s_shekar@mrcet.ac.in",
    },
    "E": {
        "DL":      "y_kalyani@mrcet.ac.in",
        "NLP":     "t_usharani@mrcet.ac.in",
        "CSE":     "m_aruna@mrcet.ac.in",
        "CV":      "ms_priya_ankit@mrcet.ac.in",
        "CC":      "a_suresh@mrcet.ac.in",
        "NLP Lab": "t_usharani@mrcet.ac.in",       # Primary: T. Usharani + M. Aruna
        "Project": "m_dilip@mrcet.ac.in",
    },
}

# ─── Timetable Data ────────────────────────────────────────────────────────
# Format: day_of_week → list of (period, subject_short_name)
# None = free period (LIBRARY/TUTORIAL — no DB slot needed)
# Lab blocks: represented as individual periods + a merged lab block

# === SECTION B === Room 4211
TIMETABLE_B = {
    1: [  # Monday
        ("I",   "CC"),
        ("II",  "CV"),
        ("III", "DL"),
        # IV-VI: NLP Lab
    ],
    2: [  # Tuesday
        ("I",   "DL"),
        ("II",  "CSE"),
        ("III", "NLP"),
        ("IV",  "CV"),
        ("V",   "CC"),
        ("VI",  None),  # TUTORIAL
    ],
    3: [  # Wednesday
        ("I",   "NLP"),
        ("II",  "CV"),
        ("III", "CSE"),
        ("IV",  "CC"),
        ("V",   "CV"),
        ("VI",  "DL"),
    ],
    4: [  # Thursday — I+II+III = Project Phase-1 Lab
        ("IV",  "DL"),
        ("V",   "CSE"),
        ("VI",  "NLP"),
    ],
    5: [  # Friday
        ("I",   "CSE"),
        ("II",  "NLP"),
        ("III", "CC"),
        # IV-VI: Project Phase-1 Lab
    ],
    6: [  # Saturday
        ("I",   "CC"),
        ("II",  "CV"),
        ("III", "NLP"),
        ("IV",  "DL"),
        ("V",   "CSE"),
        ("VI",  None),  # LIBRARY
    ],
}

LAB_BLOCKS_B = [
    # (day_of_week, start_period, end_period, subject_short_name)
    (1, "IV", "VI", "NLP Lab"),     # Mon: NLP Lab (IV-VI, 12:50-15:50)
    (4, "I",  "III", "Project"),    # Thu: Project Phase-1 Lab (I-III, 9:30-12:10)
    (5, "IV", "VI", "Project"),     # Fri: Project Phase-1 Lab (IV-VI, 12:50-15:50)
]

# === SECTION C === Room 4113
TIMETABLE_C = {
    1: [  # Monday — I+II+III = Project Phase-1 Lab
        ("IV",  "CSE"),
        ("V",   "DL"),
        ("VI",  None),  # LIBRARY
    ],
    2: [  # Tuesday
        ("I",   "CC"),
        ("II",  "NLP"),
        ("III", "DL"),
        ("IV",  "NLP"),
        ("V",   "CSE"),
        ("VI",  "CV"),
    ],
    3: [  # Wednesday
        ("I",   "CSE"),
        ("II",  "DL"),
        ("III", "CC"),
        ("IV",  "CV"),
        ("V",   "NLP"),
        ("VI",  None),  # TUTORIAL
    ],
    4: [  # Thursday
        ("I",   "DL"),
        ("II",  "CSE"),
        ("III", "CC"),
        ("IV",  "CV"),
        ("V",   "NLP"),
        ("VI",  "CC"),
    ],
    5: [  # Friday
        ("I",   "CV"),
        ("II",  "DL"),
        ("III", "CSE"),
        # IV-VI: NLP Lab
    ],
    6: [  # Saturday
        ("I",   "NLP"),
        ("II",  "CC"),
        ("III", "CV"),
        # IV-VI: Project Phase-1 Lab
    ],
}

LAB_BLOCKS_C = [
    (1, "I",  "III", "Project"),    # Mon: Project Phase-1 Lab (I-III, 9:30-12:10)
    (5, "IV", "VI", "NLP Lab"),     # Fri: NLP Lab (IV-VI, 12:50-15:50)
    (6, "IV", "VI", "Project"),     # Sat: Project Phase-1 Lab (IV-VI, 12:50-15:50)
]

# === SECTION D === Room 4214
TIMETABLE_D = {
    1: [  # Monday
        ("I",   "NLP"),
        ("II",  "DL"),
        ("III", "CSE"),
        ("IV",  "DL"),
        ("V",   "CV"),
        ("VI",  "CC"),
    ],
    2: [  # Tuesday — I+II+III = Project Phase-1 Lab
        ("IV",  "DL"),
        ("V",   "CSE"),
        ("VI",  "NLP"),
    ],
    3: [  # Wednesday — I+II+III = Project Phase-1 Lab
        ("IV",  "NLP"),
        ("V",   "CC"),
        ("VI",  "CV"),
    ],
    4: [  # Thursday
        ("I",   "CV"),
        ("II",  "DL"),
        ("III", "NLP"),
        ("IV",  "CSE"),
        ("V",   "CC"),
        ("VI",  None),  # TUTORIAL
    ],
    5: [  # Friday
        ("I",   "CC"),
        ("II",  "CSE"),
        ("III", "NLP"),
        ("IV",  "CV"),
        ("V",   "CC"),
        ("VI",  None),  # LIBRARY
    ],
    6: [  # Saturday
        ("I",   "CV"),
        ("II",  "DL"),
        ("III", "CSE"),
        # IV-VI: NLP Lab
    ],
}

LAB_BLOCKS_D = [
    (2, "I",  "III", "Project"),    # Tue: Project Phase-1 Lab (I-III, 9:30-12:10)
    (3, "I",  "III", "Project"),    # Wed: Project Phase-1 Lab (I-III, 9:30-12:10)
    (6, "IV", "VI", "NLP Lab"),     # Sat: NLP Lab (IV-VI, 12:50-15:50)
]

# === SECTION E === Room 4215
TIMETABLE_E = {
    1: [  # Monday — I+II+III = NLP Lab
        ("IV",  "CV"),
        ("V",   "CSE"),
        ("VI",  "DL"),
    ],
    2: [  # Tuesday
        ("I",   "DL"),
        ("II",  "CC"),
        ("III", "CV"),
        ("IV",  "CSE"),
        ("V",   "NLP"),
        ("VI",  None),  # TUTORIAL
    ],
    3: [  # Wednesday
        ("I",   "DL"),
        ("II",  "CSE"),
        ("III", "CV"),
        ("IV",  "NLP"),
        ("V",   "CC"),
        ("VI",  None),  # LIBRARY
    ],
    4: [  # Thursday — I+II+III = Project Phase-1 Lab
        ("IV",  "DL"),
        ("V",   "CC"),
        ("VI",  "CSE"),
    ],
    5: [  # Friday — I+II+III = Project Phase-1 Lab
        ("IV",  "CC"),
        ("V",   "NLP"),
        ("VI",  "CV"),
    ],
    6: [  # Saturday
        ("I",   "DL"),
        ("II",  "NLP"),
        ("III", "CSE"),
        ("IV",  "CV"),
        ("V",   "CC"),
        ("VI",  "NLP"),
    ],
}

LAB_BLOCKS_E = [
    (1, "I",  "III", "NLP Lab"),    # Mon: NLP Lab (I-III, 9:30-12:10)
    (4, "I",  "III", "Project"),    # Thu: Project Phase-1 Lab (I-III, 9:30-12:10)
    (5, "I",  "III", "Project"),    # Fri: Project Phase-1 Lab (I-III, 9:30-12:10)
]

# Collect all timetable/lab data per section
SECTION_TIMETABLES = {
    "B": (TIMETABLE_B, LAB_BLOCKS_B),
    "C": (TIMETABLE_C, LAB_BLOCKS_C),
    "D": (TIMETABLE_D, LAB_BLOCKS_D),
    "E": (TIMETABLE_E, LAB_BLOCKS_E),
}

# ─── Student → Section Mapping ─────────────────────────────────────────────
# From mentor's list in the timetable images:
#   Section A: 23N31A6601 – 23N31A6666 + LEs  (already done)
#   Section B: 23N31A6667 – 23N31A66A3 and 23N31A66A4 – 23N31A66D2 + LEs
#   Section C: 23N31A66D3 – 23N31A66G8 and 23N31A66G9 – 23N31A66K8 + LEs
#   Section D: 23N31A66K9 – 23N31A66P3 and 23N31A66P4 – 23N31A66T4 + LEs
#   Section E: 23N31A66T5 – 23N31A66W6 and 23N31A66W7 – 23N31A66AA + LEs
#
# Roll numbers use alphanumeric encoding: after 23N31A6699, they continue as
# 23N31A66A0, 23N31A66A1, ..., 23N31A66Z9, 23N31A66AA, etc.
# We'll assign based on a numeric ordering of the roll suffix.

def roll_suffix_to_ordinal(suffix: str) -> int:
    """Convert a roll number suffix (e.g., '6601', '66A3', '66K8') to a
    sortable integer for range comparisons.
    
    The suffix is the last 4 chars of the roll number.
    Pure numeric: 6601 → 6601
    Alphanumeric: 66A3 → 6600 + (A=10)*10 + 3 = 6703 (adjusted)
    """
    if suffix.isdigit():
        return int(suffix)
    # For alphanumeric suffixes like 66A3, 66K8, etc.
    # First 2 digits are always "66", last 2 are alphanumeric
    prefix = int(suffix[:2])  # e.g., 66
    char = suffix[2]          # e.g., 'A', 'K', etc.
    digit = suffix[3]         # e.g., '3', '8', etc.
    
    if char.isalpha():
        # A=10, B=11, ..., Z=35
        char_val = ord(char.upper()) - ord('A') + 10
    else:
        char_val = int(char)
    
    if digit.isalpha():
        digit_val = ord(digit.upper()) - ord('A') + 10
    else:
        digit_val = int(digit)
    
    # Create a sortable ordinal: prefix * 1000 + char_val * 36 + digit_val
    return prefix * 10000 + char_val * 100 + digit_val


# Section B: 23N31A6667 – 23N31A66D2  (mentor groups combined)
# Section C: 23N31A66D3 – 23N31A66K8
# Section D: 23N31A66K9 – 23N31A66T4
# Section E: 23N31A66T5 – 23N31A66AA+  (to end)

SECTION_ROLL_RANGES = {
    "B": (roll_suffix_to_ordinal("6667"), roll_suffix_to_ordinal("66D2")),
    "C": (roll_suffix_to_ordinal("66D3"), roll_suffix_to_ordinal("66K8")),
    "D": (roll_suffix_to_ordinal("66K9"), roll_suffix_to_ordinal("66T4")),
    "E": (roll_suffix_to_ordinal("66T5"), 99999999),  # To end of range
}


def determine_section(roll_number: str) -> str | None:
    """Given a roll number like '23N31A66K5', determine which section (B/C/D/E) it belongs to.
    Returns None if it doesn't match any B-E range (might be section A or LE).
    """
    if not roll_number or len(roll_number) < 10:
        return None
    
    prefix = roll_number[:6].upper()  # e.g., '23N31A'
    
    # Only handle AIML students (23N31A66xx pattern)
    if not (prefix == "23N31A" and roll_number[6:8] == "66"):
        # Could be lateral entry (24N35A) — we'll handle those separately
        return None
    
    suffix = roll_number[6:10] if len(roll_number) >= 10 else roll_number[6:]
    try:
        ordinal = roll_suffix_to_ordinal(suffix)
    except (ValueError, IndexError):
        return None
    
    for section, (low, high) in SECTION_ROLL_RANGES.items():
        if low <= ordinal <= high:
            return section
    
    return None


# ─── Helpers ────────────────────────────────────────────────────────────────

async def count_rows(session: AsyncSession, table_name: str, **filters) -> int:
    where = " AND ".join(f"{k} = :{k}" for k in filters)
    sql = f"SELECT COUNT(*) FROM {table_name}"
    if where:
        sql += f" WHERE {where}"
    result = await session.execute(text(sql), filters)
    return result.scalar()


async def ensure_user(session: AsyncSession, user_id: str, name: str, email: str, role: str, phone: str = None):
    """Create user if not exists, otherwise update phone/name."""
    exists = await count_rows(session, "users", id=user_id)
    if exists:
        # Update phone if provided (production data accuracy)
        if phone:
            await session.execute(text(
                "UPDATE users SET phone = :phone, updated_at = :now WHERE id = :id AND (phone IS NULL OR phone = '')"
            ), {"id": user_id, "phone": phone, "now": _now()})
        print(f"  ⏭️  User {email} already exists")
        return
    await session.execute(text("""
        INSERT INTO users (id, institution_id, email, role, name, phone, is_active, auth_status, first_login_completed, created_at, updated_at)
        VALUES (:id, :inst, :email, :role, :name, :phone, true, 'pending', false, :now, :now)
    """), {"id": user_id, "inst": INSTITUTION_ID, "email": email, "role": role, "name": name, "phone": phone, "now": _now()})
    print(f"  ✅ Created user: {email}")


async def ensure_faculty_profile(session: AsyncSession, user_id: str, employee_id: str, department_id: str, designation: str):
    """Create faculty profile if not exists."""
    exists = await count_rows(session, "faculty_profiles", user_id=user_id)
    if exists:
        print(f"  ⏭️  Faculty profile for {user_id} already exists")
        return
    await session.execute(text("""
        INSERT INTO faculty_profiles (user_id, employee_id, department_id, designation, created_at, updated_at)
        VALUES (:uid, :eid, :did, :desig, :now, :now)
    """), {"uid": user_id, "eid": employee_id, "did": department_id, "desig": designation, "now": _now()})
    print(f"  ✅ Created faculty profile: {employee_id}")


async def ensure_section(session: AsyncSession, section_id: str, section_name: str):
    """Create section if not exists."""
    exists = await count_rows(session, "sections", id=section_id)
    if exists:
        print(f"  ⏭️  Section {section_id} already exists")
        return
    await session.execute(text("""
        INSERT INTO sections (id, name, academic_year, semester, created_at, updated_at)
        VALUES (:id, :name, :ay, :sem, :now, :now)
    """), {"id": section_id, "name": section_name, "ay": ACADEMIC_YEAR, "sem": SEMESTER, "now": _now()})
    print(f"  ✅ Created section: {section_id}")


async def ensure_room(session: AsyncSession, room_id: str, room_number: str):
    """Create room if not exists."""
    exists = await count_rows(session, "rooms", id=room_id)
    if exists:
        print(f"  ⏭️  Room {room_id} already exists")
        return
    await session.execute(text("""
        INSERT INTO rooms (id, institution_id, department_id, room_number, building, floor,
                          latitude, longitude, geofence_radius, status, created_at, updated_at)
        VALUES (:id, :inst, :did, :rn, 'Block 4', '2', 17.5571, 78.5624, 100, 'active', :now, :now)
    """), {"id": room_id, "inst": INSTITUTION_ID, "did": DEPARTMENT_ID, "rn": room_number, "now": _now()})
    print(f"  ✅ Created room: {room_id} ({room_number})")


async def insert_timetable_slot(
    session: AsyncSession, course_code: str, faculty_id: str,
    section_id: str, room_id: str,
    day_of_week: int, start_time: time, end_time: time,
    slot_type: str = "regular"
):
    """Insert a timetable slot, skipping duplicates."""
    result = await session.execute(text("""
        SELECT COUNT(*) FROM timetable_slots
        WHERE course_code = :cc AND faculty_id = :fid AND section_id = :sid
        AND day_of_week = :dow AND start_time = :st
    """), {"cc": course_code, "fid": faculty_id, "sid": section_id, "dow": day_of_week, "st": start_time})
    if result.scalar() > 0:
        return
    await session.execute(text("""
        INSERT INTO timetable_slots (course_code, faculty_id, section_id, room_id, slot_type, day_of_week, start_time, end_time, created_at, updated_at)
        VALUES (:cc, :fid, :sid, :rid, :st, :dow, :start, :end, :now, :now)
    """), {
        "cc": course_code, "fid": faculty_id, "sid": section_id, "rid": room_id,
        "st": slot_type, "dow": day_of_week, "start": start_time, "end": end_time, "now": _now()
    })


async def ensure_enrollment(session: AsyncSession, student_id: str, course_code: str, section_id: str):
    """Create enrollment if not exists."""
    exists = await count_rows(
        session, "enrollments",
        student_id=student_id, course_code=course_code,
        section_id=section_id, academic_year=ACADEMIC_YEAR, semester=SEMESTER
    )
    if exists:
        return
    await session.execute(text("""
        INSERT INTO enrollments (student_id, course_code, section_id, academic_year, semester, status)
        VALUES (:sid, :cc, :sec, :ay, :sem, 'active')
    """), {"sid": student_id, "cc": course_code, "sec": section_id, "ay": ACADEMIC_YEAR, "sem": SEMESTER})


async def ensure_faculty_allocation(
    session: AsyncSession, faculty_id: str, course_code: str,
    section_id: str, is_primary: bool = True
):
    """Create faculty allocation if not exists. Handles missing regulation gracefully."""
    # Check if allocation already exists
    result = await session.execute(text("""
        SELECT COUNT(*) FROM faculty_allocations
        WHERE faculty_id = :fid AND course_code = :cc AND section_id = :sid
        AND academic_year = :ay AND semester = :sem
    """), {"fid": faculty_id, "cc": course_code, "sid": section_id, "ay": ACADEMIC_YEAR, "sem": 1})
    if result.scalar() > 0:
        return

    # Try to find a regulation ID
    reg_result = await session.execute(text(
        "SELECT id FROM regulations ORDER BY created_at DESC LIMIT 1"
    ))
    reg_row = reg_result.fetchone()
    if not reg_row:
        # Skip allocation if no regulation exists — timetable slots are still valid
        return

    import uuid
    alloc_id = str(uuid.uuid4())
    await session.execute(text("""
        INSERT INTO faculty_allocations (id, institution_id, faculty_id, course_code, section_id,
                                        academic_year, semester, regulation_id, is_primary, is_active, created_at, updated_at)
        VALUES (:id, :inst, :fid, :cc, :sid, :ay, :sem, :rid, :pri, true, :now, :now)
    """), {
        "id": alloc_id, "inst": INSTITUTION_ID, "fid": faculty_id, "cc": course_code,
        "sid": section_id, "ay": ACADEMIC_YEAR, "sem": 1,
        "rid": reg_row[0], "pri": is_primary, "now": _now()
    })


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


# ─── Main ───────────────────────────────────────────────────────────────────

async def seed():
    engine = create_async_engine(DATABASE_URL)
    async_session = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async with async_session() as session:
        print("\n" + "=" * 70)
        print("SEEDING: CSE(AIML) Sections B, C, D, E — 2026-27 I-Sem")
        print("=" * 70)

        # ── Step 1: Faculty ─────────────────────────────────────────────
        print("\n👩‍🏫 [Step 1] Ensuring all faculty users and profiles...")
        for fac in ALL_FACULTY:
            await ensure_user(session, fac["id"], fac["name"], fac["email"], "faculty", fac["phone"])
            await ensure_faculty_profile(session, fac["id"], fac["employee_id"], DEPARTMENT_ID, fac["designation"])

        # ── Step 2: Rooms ───────────────────────────────────────────────
        print("\n🏢 [Step 2] Ensuring rooms exist...")
        await ensure_room(session, "room_4211", "4211")
        await ensure_room(session, "room_4113", "4113")
        await ensure_room(session, "room_4214", "4214")
        await ensure_room(session, "room_4215", "4215")

        # ── Step 3: Sections ────────────────────────────────────────────
        print("\n🏫 [Step 3] Creating sections...")
        for sec_letter, sec_info in SECTIONS.items():
            await ensure_section(session, sec_info["id"], sec_info["name"])

        # ── Step 4: Clear old timetable slots (from previous cloned-from-A approach)
        print("\n🗑️  [Step 4] Clearing old timetable slots for sections B-E...")
        for sec_letter, sec_info in SECTIONS.items():
            sid = sec_info["id"]

            # Delete dependent records in correct FK order:
            # attendance_audit + attendance_decisions → attendance_records
            # attendance_records + session_attendees → attendance_sessions
            # attendance_sessions + faculty_period_alerts + timetable_overrides → timetable_slots

            slot_ids_query = "SELECT id FROM timetable_slots WHERE section_id = :sid"
            session_ids_query = f"SELECT id FROM attendance_sessions WHERE slot_id IN ({slot_ids_query})"
            record_ids_query = f"SELECT id FROM attendance_records WHERE session_id IN ({session_ids_query})"

            # Level 3: attendance_audit, attendance_decisions → attendance_records
            await session.execute(text(f"DELETE FROM attendance_audit WHERE attendance_record_id IN ({record_ids_query})"), {"sid": sid})
            await session.execute(text(f"DELETE FROM attendance_decisions WHERE attendance_record_id IN ({record_ids_query})"), {"sid": sid})

            # Level 2: attendance_records, session_attendees → attendance_sessions
            await session.execute(text(f"DELETE FROM attendance_records WHERE session_id IN ({session_ids_query})"), {"sid": sid})
            await session.execute(text(f"DELETE FROM session_attendees WHERE session_id IN ({session_ids_query})"), {"sid": sid})

            # Level 1: attendance_sessions, faculty_period_alerts, timetable_overrides → timetable_slots
            await session.execute(text(f"DELETE FROM attendance_sessions WHERE slot_id IN ({slot_ids_query})"), {"sid": sid})
            await session.execute(text(f"DELETE FROM faculty_period_alerts WHERE timetable_slot_id IN ({slot_ids_query})"), {"sid": sid})
            await session.execute(text(f"DELETE FROM timetable_overrides WHERE slot_id IN ({slot_ids_query})"), {"sid": sid})

            # Level 0: timetable_slots
            result = await session.execute(text(
                "DELETE FROM timetable_slots WHERE section_id = :sid"
            ), {"sid": sid})
            deleted = result.rowcount
            if deleted > 0:
                print(f"  🗑️  Deleted {deleted} old slots for {sid}")

        # ── Step 5: Insert timetable slots ──────────────────────────────
        print("\n📅 [Step 5] Inserting timetable slots...")
        total_slots = 0

        for sec_letter, (timetable, lab_blocks) in SECTION_TIMETABLES.items():
            sec_info = SECTIONS[sec_letter]
            section_id = sec_info["id"]
            room_id = sec_info["room_id"]
            faculty_map = FACULTY_MAP[sec_letter]
            slot_count = 0

            # Theory slots
            for day_of_week, periods in timetable.items():
                for period_name, subject in periods:
                    if subject is None:
                        continue  # LIBRARY/TUTORIAL — no DB slot
                    course_code = COURSES[subject]
                    faculty_id = faculty_map[subject]
                    start, end = PERIODS[period_name]
                    await insert_timetable_slot(
                        session, course_code, faculty_id, section_id, room_id,
                        day_of_week, start, end, "regular"
                    )
                    slot_count += 1

            # Lab blocks
            for day, start_period, end_period, subject in lab_blocks:
                course_code = COURSES[subject]
                faculty_id = faculty_map[subject]
                start_time = PERIODS[start_period][0]   # Start of first period
                end_time = PERIODS[end_period][1]        # End of last period
                await insert_timetable_slot(
                    session, course_code, faculty_id, section_id, room_id,
                    day, start_time, end_time, "lab"
                )
                slot_count += 1

            print(f"  📊 Section {sec_letter}: {slot_count} slots")
            total_slots += slot_count

        print(f"  📊 Total slots across B-E: {total_slots}")

        # ── Step 6: Map students to sections ────────────────────────────
        print("\n👨‍🎓 [Step 6] Mapping students to sections...")
        # Fetch all AIML students (department_id = dept_ci_001)
        result = await session.execute(text("""
            SELECT sp.roll_number, sp.user_id, sp.section_id
            FROM student_profiles sp
            JOIN users u ON u.id = sp.user_id
            WHERE sp.department_id = :did
            AND u.is_active = true
            AND u.role = 'student'
        """), {"did": DEPARTMENT_ID})
        students = result.fetchall()
        print(f"  Found {len(students)} AIML students in database")

        mapped_counts = {"B": 0, "C": 0, "D": 0, "E": 0, "skip": 0, "le_mapped": 0}

        for roll_number, user_id, current_section_id in students:
            section = determine_section(roll_number)
            if section is None:
                # Could be Section A (already done) or lateral entry
                # Try lateral entry mapping for 24N35A students
                if roll_number.upper().startswith("24N35A"):
                    # Lateral entries — assign based on mentor's list ranges
                    # For now, skip — they'll be handled via the "LE'S" suffix in each section
                    mapped_counts["skip"] += 1
                else:
                    mapped_counts["skip"] += 1
                continue

            target_section_id = SECTIONS[section]["id"]
            if current_section_id != target_section_id:
                await session.execute(text("""
                    UPDATE student_profiles
                    SET section_id = :sid, updated_at = :now
                    WHERE roll_number = :roll
                """), {"sid": target_section_id, "now": _now(), "roll": roll_number})
                mapped_counts[section] += 1
            else:
                # Already in correct section
                pass

        print(f"  📊 Students mapped: B={mapped_counts['B']}, C={mapped_counts['C']}, D={mapped_counts['D']}, E={mapped_counts['E']}")
        print(f"  ⏭️  Skipped (Section A / Lateral Entry): {mapped_counts['skip']}")

        # ── Step 7: Create enrollments ──────────────────────────────────
        print("\n📋 [Step 7] Creating enrollments for sections B-E...")
        enrollment_count = 0

        for sec_letter, sec_info in SECTIONS.items():
            section_id = sec_info["id"]
            # Get all students in this section
            result = await session.execute(text("""
                SELECT sp.user_id FROM student_profiles sp
                JOIN users u ON u.id = sp.user_id
                WHERE sp.section_id = :sid AND u.is_active = true
            """), {"sid": section_id})
            section_students = [row[0] for row in result.fetchall()]

            for student_id in section_students:
                for subject, course_code in COURSES.items():
                    await ensure_enrollment(session, student_id, course_code, section_id)
                    enrollment_count += 1

            print(f"  Section {sec_letter}: {len(section_students)} students enrolled in {len(COURSES)} courses")

        print(f"  📊 Total enrollment records processed: {enrollment_count}")

        # ── Step 8: Faculty allocations ─────────────────────────────────
        print("\n📋 [Step 8] Creating faculty allocations...")
        alloc_count = 0
        for sec_letter in SECTIONS:
            section_id = SECTIONS[sec_letter]["id"]
            faculty_map = FACULTY_MAP[sec_letter]
            for subject, faculty_id in faculty_map.items():
                course_code = COURSES[subject]
                await ensure_faculty_allocation(session, faculty_id, course_code, section_id)
                alloc_count += 1
        print(f"  📊 Faculty allocations processed: {alloc_count}")

        # ── Commit ──────────────────────────────────────────────────────
        await session.commit()
        print("\n" + "=" * 70)
        print("✅ SEED COMPLETE — All data committed")
        print("=" * 70)

        # ── Summary ─────────────────────────────────────────────────────
        print(f"\n  Institution:   {INSTITUTION_ID}")
        print(f"  Department:    {DEPARTMENT_ID} (AIML)")
        print(f"  Academic Year: {ACADEMIC_YEAR}")
        print(f"  Semester:      {SEMESTER}")
        print(f"  Sections:      {', '.join(s['id'] for s in SECTIONS.values())}")
        print(f"  Rooms:         4211, 4113, 4214, 4215")
        print(f"  Faculty:       {len(ALL_FACULTY)} total")
        print(f"  Timetable:     {total_slots} slots across 4 sections")
        print(f"  Enrollments:   {enrollment_count}")
        print(f"  Allocations:   {alloc_count}")

        # Verification: Slot counts per section
        print("\n  📊 Verification — Slot counts per section:")
        for sec_letter, sec_info in SECTIONS.items():
            result = await session.execute(text(
                "SELECT COUNT(*) FROM timetable_slots WHERE section_id = :sid"
            ), {"sid": sec_info["id"]})
            count = result.scalar()
            print(f"    {sec_info['id']}: {count} slots")

        # Verification: Student counts per section
        print("\n  📊 Verification — Student counts per section:")
        for sec_letter, sec_info in SECTIONS.items():
            result = await session.execute(text("""
                SELECT COUNT(*) FROM student_profiles sp
                JOIN users u ON u.id = sp.user_id
                WHERE sp.section_id = :sid AND u.is_active = true
            """), {"sid": sec_info["id"]})
            count = result.scalar()
            print(f"    {sec_info['id']}: {count} students")

        print("=" * 70)

    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(seed())
