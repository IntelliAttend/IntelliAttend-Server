"""
Seed official CSE-AIML timetables from MRCEt timetable images.
One row = one period. Labs stored as individual period rows.
"""
import asyncio
from datetime import time
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

DB_URL = "postgresql+asyncpg://intelliattend:intelliattend_dev@localhost:5432/intelliattend_school"

P = {
    "P1": (time(9,30), time(10,20)),
    "P2": (time(10,20), time(11,10)),
    "P3": (time(11,20), time(12,10)),
    "P4": (time(12,50), time(13,50)),
    "P5": (time(13,50), time(14,50)),
    "P6": (time(14,50), time(15,50)),
}

DAYS = {1: "Monday", 2: "Tuesday", 3: "Wednesday", 4: "Thursday", 5: "Friday", 6: "Saturday"}

# Official timetable data: (day, period, course_code, slot_type)
# Section A (Room 4210)
SECTION_A = [
    (1, "P1", "AIML401", "regular"), (1, "P2", "AIML403", "regular"), (1, "P3", "AIML404", "regular"),
    (1, "P4", "AIML405", "regular"), (1, "P5", "AIML402", "regular"), (1, "P6", "AIML403", "regular"),
    (2, "P1", "AIML402", "regular"), (2, "P2", "AIML404", "regular"), (2, "P3", "AIML405", "regular"),
    (2, "P4", "AIML403", "regular"), (2, "P5", "AIML401", "regular"), (2, "P6", "AIML408", "regular"),
    (3, "P1", "AIML405", "regular"), (3, "P2", "AIML402", "regular"), (3, "P3", "AIML401", "regular"),
    (3, "P4", "AIML406", "lab"), (3, "P5", "AIML406", "lab"), (3, "P6", "AIML406", "lab"),
    (4, "P1", "AIML405", "regular"), (4, "P2", "AIML403", "regular"), (4, "P3", "AIML404", "regular"),
    (4, "P4", "AIML407", "lab"), (4, "P5", "AIML407", "lab"), (4, "P6", "AIML407", "lab"),
    (5, "P1", "AIML402", "regular"), (5, "P2", "AIML401", "regular"), (5, "P3", "AIML404", "regular"),
    (5, "P4", "AIML406", "lab"), (5, "P5", "AIML406", "lab"), (5, "P6", "AIML406", "lab"),
    (6, "P1", "AIML401", "regular"), (6, "P2", "AIML403", "regular"), (6, "P3", "AIML402", "regular"),
    (6, "P4", "AIML405", "regular"), (6, "P5", "AIML404", "regular"), (6, "P6", "AIML409", "regular"),
]

# Section B (Room 4211)
SECTION_B = [
    (1, "P1", "AIML405", "regular"), (1, "P2", "AIML404", "regular"), (1, "P3", "AIML401", "regular"),
    (1, "P4", "AIML407", "lab"), (1, "P5", "AIML407", "lab"), (1, "P6", "AIML407", "lab"),
    (2, "P1", "AIML401", "regular"), (2, "P2", "AIML403", "regular"), (2, "P3", "AIML402", "regular"),
    (2, "P4", "AIML404", "regular"), (2, "P5", "AIML405", "regular"), (2, "P6", "AIML409", "regular"),
    (3, "P1", "AIML402", "regular"), (3, "P2", "AIML404", "regular"), (3, "P3", "AIML403", "regular"),
    (3, "P4", "AIML405", "regular"), (3, "P5", "AIML404", "regular"), (3, "P6", "AIML401", "regular"),
    (4, "P1", "AIML406", "lab"), (4, "P2", "AIML406", "lab"), (4, "P3", "AIML406", "lab"),
    (4, "P4", "AIML401", "regular"), (4, "P5", "AIML403", "regular"), (4, "P6", "AIML402", "regular"),
    (5, "P1", "AIML403", "regular"), (5, "P2", "AIML402", "regular"), (5, "P3", "AIML405", "regular"),
    (5, "P4", "AIML406", "lab"), (5, "P5", "AIML406", "lab"), (5, "P6", "AIML406", "lab"),
    (6, "P1", "AIML405", "regular"), (6, "P2", "AIML404", "regular"), (6, "P3", "AIML402", "regular"),
    (6, "P4", "AIML401", "regular"), (6, "P5", "AIML403", "regular"), (6, "P6", "AIML408", "regular"),
]

# Section C (Room 4113)
SECTION_C = [
    (1, "P1", "AIML406", "lab"), (1, "P2", "AIML406", "lab"), (1, "P3", "AIML406", "lab"),
    (1, "P4", "AIML403", "regular"), (1, "P5", "AIML401", "regular"), (1, "P6", "AIML408", "regular"),
    (2, "P1", "AIML405", "regular"), (2, "P2", "AIML402", "regular"), (2, "P3", "AIML401", "regular"),
    (2, "P4", "AIML402", "regular"), (2, "P5", "AIML403", "regular"), (2, "P6", "AIML404", "regular"),
    (3, "P1", "AIML403", "regular"), (3, "P2", "AIML401", "regular"), (3, "P3", "AIML405", "regular"),
    (3, "P4", "AIML404", "regular"), (3, "P5", "AIML402", "regular"), (3, "P6", "AIML409", "regular"),
    (4, "P1", "AIML401", "regular"), (4, "P2", "AIML403", "regular"), (4, "P3", "AIML405", "regular"),
    (4, "P4", "AIML404", "regular"), (4, "P5", "AIML402", "regular"), (4, "P6", "AIML405", "regular"),
    (5, "P1", "AIML404", "regular"), (5, "P2", "AIML401", "regular"), (5, "P3", "AIML403", "regular"),
    (5, "P4", "AIML407", "lab"), (5, "P5", "AIML407", "lab"), (5, "P6", "AIML407", "lab"),
    (6, "P1", "AIML402", "regular"), (6, "P2", "AIML405", "regular"), (6, "P3", "AIML404", "regular"),
    (6, "P4", "AIML406", "lab"), (6, "P5", "AIML406", "lab"), (6, "P6", "AIML406", "lab"),
]

# Section D (Room 4214)
SECTION_D = [
    (1, "P1", "AIML402", "regular"), (1, "P2", "AIML401", "regular"), (1, "P3", "AIML403", "regular"),
    (1, "P4", "AIML401", "regular"), (1, "P5", "AIML404", "regular"), (1, "P6", "AIML405", "regular"),
    (2, "P1", "AIML407", "lab"), (2, "P2", "AIML407", "lab"), (2, "P3", "AIML407", "lab"),
    (2, "P4", "AIML401", "regular"), (2, "P5", "AIML403", "regular"), (2, "P6", "AIML402", "regular"),
    (3, "P1", "AIML407", "lab"), (3, "P2", "AIML407", "lab"), (3, "P3", "AIML407", "lab"),
    (3, "P4", "AIML402", "regular"), (3, "P5", "AIML405", "regular"), (3, "P6", "AIML404", "regular"),
    (4, "P1", "AIML404", "regular"), (4, "P2", "AIML401", "regular"), (4, "P3", "AIML402", "regular"),
    (4, "P4", "AIML403", "regular"), (4, "P5", "AIML405", "regular"), (4, "P6", "AIML409", "regular"),
    (5, "P1", "AIML405", "regular"), (5, "P2", "AIML403", "regular"), (5, "P3", "AIML402", "regular"),
    (5, "P4", "AIML404", "regular"), (5, "P5", "AIML405", "regular"), (5, "P6", "AIML408", "regular"),
    (6, "P1", "AIML404", "regular"), (6, "P2", "AIML401", "regular"), (6, "P3", "AIML403", "regular"),
    (6, "P4", "AIML407", "lab"), (6, "P5", "AIML407", "lab"), (6, "P6", "AIML407", "lab"),
]

# Section E (Room 4215)
SECTION_E = [
    (1, "P1", "AIML407", "lab"), (1, "P2", "AIML407", "lab"), (1, "P3", "AIML407", "lab"),
    (1, "P4", "AIML404", "regular"), (1, "P5", "AIML403", "regular"), (1, "P6", "AIML401", "regular"),
    (2, "P1", "AIML401", "regular"), (2, "P2", "AIML405", "regular"), (2, "P3", "AIML404", "regular"),
    (2, "P4", "AIML403", "regular"), (2, "P5", "AIML402", "regular"), (2, "P6", "AIML409", "regular"),
    (3, "P1", "AIML401", "regular"), (3, "P2", "AIML403", "regular"), (3, "P3", "AIML404", "regular"),
    (3, "P4", "AIML402", "regular"), (3, "P5", "AIML405", "regular"), (3, "P6", "AIML408", "regular"),
    (4, "P1", "AIML406", "lab"), (4, "P2", "AIML406", "lab"), (4, "P3", "AIML406", "lab"),
    (4, "P4", "AIML401", "regular"), (4, "P5", "AIML405", "regular"), (4, "P6", "AIML403", "regular"),
    (5, "P1", "AIML406", "lab"), (5, "P2", "AIML406", "lab"), (5, "P3", "AIML406", "lab"),
    (5, "P4", "AIML405", "regular"), (5, "P5", "AIML402", "regular"), (5, "P6", "AIML404", "regular"),
    (6, "P1", "AIML401", "regular"), (6, "P2", "AIML402", "regular"), (6, "P3", "AIML403", "regular"),
    (6, "P4", "AIML404", "regular"), (6, "P5", "AIML405", "regular"), (6, "P6", "AIML402", "regular"),
]

# Faculty assignments per section
FACULTY_MAP = {
    "A": {
        "AIML401": "y_kalyani@mrcet.ac.in", "AIML402": "t_usharani@mrcet.ac.in", "AIML403": "m_sai_krishna@mrcet.ac.in",
        "AIML404": "ms_priya_ankit@mrcet.ac.in", "AIML405": "sk_dilshad@mrcet.ac.in", "AIML406": "t_usharani@mrcet.ac.in",
        "AIML407": "t_naveena@mrcet.ac.in", "AIML408": "t_usharani@mrcet.ac.in", "AIML409": "t_naveena@mrcet.ac.in",
    },
    "B": {
        "AIML401": "ms_sk_mubeen_taj@mrcet.ac.in", "AIML402": "k_basheebarani@mrcet.ac.in", "AIML403": "m_sai_krishna@mrcet.ac.in",
        "AIML404": "ms_priya_ankit@mrcet.ac.in", "AIML405": "sk_dilshad@mrcet.ac.in", "AIML406": "k_basheebarani@mrcet.ac.in",
        "AIML407": "s_shekar@mrcet.ac.in", "AIML408": "k_basheebarani@mrcet.ac.in", "AIML409": "ms_sk_mubeen_taj@mrcet.ac.in",
    },
    "C": {
        "AIML401": "y_kalyani@mrcet.ac.in", "AIML402": "k_basheebarani@mrcet.ac.in", "AIML403": "m_aruna@mrcet.ac.in",
        "AIML404": "ms_priya_ankit@mrcet.ac.in", "AIML405": "sk_dilshad@mrcet.ac.in", "AIML406": "k_basheebarani@mrcet.ac.in",
        "AIML407": "s_shekar@mrcet.ac.in", "AIML408": "sk_dilshad@mrcet.ac.in", "AIML409": "y_kalyani@mrcet.ac.in",
    },
    "D": {
        "AIML401": "y_kalyani@mrcet.ac.in", "AIML402": "k_basheebarani@mrcet.ac.in", "AIML403": "m_sai_krishna@mrcet.ac.in",
        "AIML404": "ms_priya_ankit@mrcet.ac.in", "AIML405": "sk_dilshad@mrcet.ac.in", "AIML406": "k_basheebarani@mrcet.ac.in",
        "AIML407": "s_shekar@mrcet.ac.in", "AIML408": "m_sai_krishna@mrcet.ac.in", "AIML409": "y_kalyani@mrcet.ac.in",
    },
    "E": {
        "AIML401": "y_kalyani@mrcet.ac.in", "AIML402": "t_usharani@mrcet.ac.in", "AIML403": "m_aruna@mrcet.ac.in",
        "AIML404": "ms_priya_ankit@mrcet.ac.in", "AIML405": "sk_dilshad@mrcet.ac.in", "AIML406": "t_usharani@mrcet.ac.in",
        "AIML407": "m_dilip@mrcet.ac.in", "AIML408": "m_aruna@mrcet.ac.in", "AIML409": "t_usharani@mrcet.ac.in",
    },
}

ROOM_MAP = {"A": "room_4210", "B": "room_4211", "C": "room_4113", "D": "room_4214", "E": "room_4215"}

SECTIONS = {"A": SECTION_A, "B": SECTION_B, "C": SECTION_C, "D": SECTION_D, "E": SECTION_E}

async def seed():
    engine = create_async_engine(DB_URL)
    
    for sec_letter, slots in SECTIONS.items():
        sec_id = f"CSE-AIML-{sec_letter}_2026"
        faculty = FACULTY_MAP[sec_letter]
        room = ROOM_MAP[sec_letter]
        
        async with engine.begin() as conn:
            for day, period, course, slot_type in slots:
                st, et = P[period]
                fac = faculty.get(course, "admin@mrcet.ac.in")
                await conn.execute(text("""
                    INSERT INTO timetable_slots 
                    (section_id, course_code, faculty_id, room_id, day_of_week, start_time, end_time, slot_type)
                    VALUES (:sec, :course, :faculty, :room, :day, :st, :et, :type)
                """), {"sec": sec_id, "course": course, "faculty": fac, "room": room,
                       "day": day, "st": st, "et": et, "type": slot_type})
        
        print(f"  Section {sec_letter} ({room}): {len(slots)} slots")
    
    # Verify
    async with engine.connect() as conn:
        result = await conn.execute(text("""
            SELECT section_id, slot_type, COUNT(*) FROM timetable_slots 
            WHERE section_id LIKE '%_2026' GROUP BY section_id, slot_type ORDER BY section_id
        """))
        print("\n=== Final counts ===")
        for row in result.fetchall():
            print(f"  {row[0]}: {row[1]} x{row[2]}")
    
    await engine.dispose()

asyncio.run(seed())
