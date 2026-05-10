"""
Seed Section E (CSE-AIML-E_2025) - III B.TECH AIML II SEM-E
Room: 4103, Class In-charge: Ms PRIYA ANIKET (7757025318)

ANOMALIES IN OFFICIAL DOCUMENT (corrected here):
- FSD LAB listed as R22A0513 (same as FSD) → corrected to R22A0589
- SL listed as R22A69 (truncated) → corrected to R22A0519
"""

import asyncio
import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.firebase import db
from google.cloud.firestore import FieldFilter

SECTION_ID = "CSE-AIML-E_2025"
CLASSROOM = "room_4103"

SUBJECTS = [
    {"id": "R22A0513", "code": "R22A0513", "name": "Full Stack Development", "abbreviation": "FSD"},
    {"id": "R22A0525", "code": "R22A0525", "name": "Big Data Analytics", "abbreviation": "BDA"},
    {"id": "R22A6604", "code": "R22A6604", "name": "Knowledge Representation and Reasoning", "abbreviation": "KRR"},
    {"id": "R22A6616", "code": "R22A6616", "name": "IoT and Its Applications", "abbreviation": "IOTA"},
    {"id": "R22A0519", "code": "R22A0519", "name": "Scripting Languages", "abbreviation": "SL"},
    {"id": "R22A0589", "code": "R22A0589", "name": "Full Stack Development Lab", "abbreviation": "FSD_LAB"},
    {"id": "R22A0590", "code": "R22A0590", "name": "Big Data Analytics Lab", "abbreviation": "BDA_LAB"},
    {"id": "R22A6693", "code": "R22A6693", "name": "Application Development-II", "abbreviation": "APP_DEV"},
    {"id": "R22A0085", "code": "R22A0085", "name": "Professional Skill Development-II", "abbreviation": "PSD"},
]

FACULTY = [
    {
        "id": "ms_p_swapna@mrcet.ac.in",
        "email": "ms_p_swapna@mrcet.ac.in",
        "name": "Ms. P Swapna",
        "department": "Computer Science and Engineering (AI&ML)",
        "designation": "Assistant Professor",
        "contact": "9494714451",
        "subjects": ["R22A0513", "R22A0589"],
    },
    {
        "id": "dr_m_gayatri@mrcet.ac.in",
        "email": "dr_m_gayatri@mrcet.ac.in",
        "name": "Dr. M Gayatri",
        "department": "Computer Science and Engineering (AI&ML)",
        "designation": "Professor",
        "contact": "9293559948",
        "subjects": ["R22A0525", "R22A0590"],
    },
    {
        "id": "g_archana@mrcet.ac.in",
        "email": "g_archana@mrcet.ac.in",
        "name": "G Archana",
        "department": "Computer Science and Engineering (AI&ML)",
        "designation": "Assistant Professor",
        "contact": "8978017545",
        "subjects": ["R22A6604"],
    },
    {
        "id": "k_bhavana@mrcet.ac.in",
        "email": "k_bhavana@mrcet.ac.in",
        "name": "K Bhavana",
        "department": "Computer Science and Engineering (AI&ML)",
        "designation": "Assistant Professor",
        "contact": "9550542604",
        "subjects": ["R22A6616"],
    },
    {
        "id": "ms_priya_ankit@mrcet.ac.in",
        "email": "ms_priya_ankit@mrcet.ac.in",
        "name": "Ms. Priya Ankit",
        "department": "Computer Science and Engineering (AI&ML)",
        "designation": "Assistant Professor",
        "contact": "7757025318",
        "subjects": ["R22A0519", "R22A0589", "R22A0590", "R22A6693"],
    },
    {
        "id": "hs_dept@mrcet.ac.in",
        "email": "hs_dept@mrcet.ac.in",
        "name": "H&S Department",
        "department": "Humanities & Sciences",
        "designation": "Department",
        "subjects": ["R22A0085"],
    },
]

PERIODS = {
    1: ("09:30", "10:20"),
    2: ("10:20", "11:10"),
    3: ("11:20", "12:10"),
    4: ("12:50", "13:50"),
    5: ("13:50", "14:50"),
    6: ("14:50", "15:50"),
}

WEEKLY_SCHEDULE = {
    "Monday":    ["KRR",  "BDA",  "FSD",  "IOTA", "SL",   "KRR"],
    "Tuesday":   ["IOTA", "KRR",  "FSD",  "SL",   "BDA",  "FSD"],
    "Wednesday": ["BDA",  "KRR",  "FSD",  "BDA",  "SL",   "IOTA"],
    "Thursday":  ["SL",   "IOTA", "KRR",  "SL",   "BDA",  "FSD"],
    "Friday":    ["IOTA", "BDA",  "FSD",  "IOTA", "SL",   "KRR"],
    "Saturday":  ["SL",   "IOTA", "BDA",  "FSD",  "KRR",  "SL"],
}

ABBREV_TO_SUBJECT = {
    "FSD": "R22A0513", "BDA": "R22A0525", "KRR": "R22A6604",
    "IOTA": "R22A6616", "SL": "R22A0519", "FSD_LAB": "R22A0589",
    "BDA_LAB": "R22A0590", "APP_DEV": "R22A6693", "PSD": "R22A0085",
}

SUBJECT_TO_FACULTY = {
    "R22A0513": "ms_p_swapna@mrcet.ac.in",
    "R22A0525": "dr_m_gayatri@mrcet.ac.in",
    "R22A6604": "g_archana@mrcet.ac.in",
    "R22A6616": "k_bhavana@mrcet.ac.in",
    "R22A0519": "ms_priya_ankit@mrcet.ac.in",
    "R22A0589": ["ms_p_swapna@mrcet.ac.in", "ms_priya_ankit@mrcet.ac.in"],
    "R22A0590": ["dr_m_gayatri@mrcet.ac.in", "ms_priya_ankit@mrcet.ac.in"],
    "R22A6693": ["ms_priya_ankit@mrcet.ac.in"],
    "R22A0085": "hs_dept@mrcet.ac.in",
}

SUBJECT_NAMES = {s["id"]: s["name"] for s in SUBJECTS}


async def seed():
    print("=" * 70)
    print("SEEDING SECTION E: CSE-AIML-E_2025")
    print("=" * 70)

    print("\n[1] Creating/Updating Subjects...")
    batch = db.batch()
    for subj in SUBJECTS:
        ref = db.collection("subjects").document(subj["id"])
        batch.set(ref, subj)
    await batch.commit()
    print(f"  ✅ {len(SUBJECTS)} subjects upserted")
    for s in SUBJECTS:
        print(f"     {s['code']:12s} → {s['name']}")

    print("\n[2] Creating/Updating Faculty...")
    for fac in FACULTY:
        ref = db.collection("faculties").document(fac["id"])
        doc = await ref.get()
        data = {
            "email": fac["email"],
            "name": fac["name"],
            "department": fac["department"],
            "designation": fac["designation"],
            "subjects_assigned": fac["subjects"],
            "is_registered": doc.exists and doc.to_dict().get("is_registered", False),
            "account_status": "ACTIVE",
            "role": "faculty",
        }
        if fac.get("contact"):
            data["contact"] = fac["contact"]
        await ref.set(data, merge=True)
    print(f"  ✅ {len(FACULTY)} faculty upserted")
    for f in FACULTY:
        subs = ", ".join(f["subjects"])
        print(f"     {f['name']:25s} → {f['email']} | {subs}")

    print("\n[3] Deleting existing Section E timetable slots...")
    old_slots = await db.collection("timetable_slots").where(
        filter=FieldFilter("section_id", "==", SECTION_ID)
    ).get()
    print(f"  Found {len(old_slots)} old slots to remove")
    if old_slots:
        batch = db.batch()
        for doc in old_slots:
            batch.delete(doc.reference)
        await batch.commit()
    print(f"  ✅ Deleted {len(old_slots)} old slots")

    print("\n[4] Creating timetable slots...")
    slot_count = 0
    batch = db.batch()
    for day, subjects in WEEKLY_SCHEDULE.items():
        for period_idx, abbrev in enumerate(subjects, start=1):
            subject_id = ABBREV_TO_SUBJECT[abbrev]
            start_time, end_time = PERIODS[period_idx]
            faculty = SUBJECT_TO_FACULTY[subject_id]

            if isinstance(faculty, list):
                faculty_id = faculty[0]
                faculty_emails = faculty
            else:
                faculty_id = faculty
                faculty_emails = [faculty]

            slot_id = f"SLOT_{SECTION_ID}_{day}_P{period_idx}"
            ref = db.collection("timetable_slots").document(slot_id)

            slot_data = {
                "slot_id": slot_id,
                "section_id": SECTION_ID,
                "subject_id": subject_id,
                "subject_code": subject_id,
                "subject_name": SUBJECT_NAMES[subject_id],
                "subject_abbreviation": abbrev,
                "faculty_id": faculty_id,
                "faculty_emails": faculty_emails,
                "classroom_id": CLASSROOM,
                "day_of_week": day,
                "period": period_idx,
                "start_time": start_time,
                "end_time": end_time,
                "slot_type": "L" if "LAB" not in abbrev else "LAB",
                "created_at": "2026-05-06T00:00:00Z",
            }

            batch.set(ref, slot_data)
            slot_count += 1

    await batch.commit()
    print(f"  ✅ Created {slot_count} timetable slots")

    print("\n[5] Updating section metadata...")
    section_ref = db.collection("sections").document(SECTION_ID)
    await section_ref.set({
        "section_id": SECTION_ID,
        "section_name": "CSE_AIML_E",
        "department_id": "dept_ci_001",
        "year": 3,
        "semester": "II-Sem",
        "academic_year": "2024-25",
        "class_teacher_contact": "7757025318",
        "class_teacher_name": "Ms PRIYA ANIKET",
        "default_classroom_id": CLASSROOM,
        "enrollment_count_cached": 64,
        "campus_id": "mrcet_main",
    }, merge=True)
    print(f"  ✅ Section metadata updated")

    print("\n[6] Verification...")
    total = await db.collection("timetable_slots").where(
        filter=FieldFilter("section_id", "==", SECTION_ID)
    ).count().get()
    print(f"  Total slots for {SECTION_ID}: {total[0][0].value}")

    for day in ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]:
        slots = await db.collection("timetable_slots").where(
            filter=FieldFilter("section_id", "==", SECTION_ID)
        ).where(
            filter=FieldFilter("day_of_week", "==", day)
        ).get()
        slots_sorted = sorted(slots, key=lambda s: s.to_dict().get("period", 0))
        subj_list = []
        for s in slots_sorted:
            d = s.to_dict()
            subj_list.append(d.get("subject_abbreviation", "?"))
        print(f"  {day:12s} → {' | '.join(subj_list)}")

    print("\n" + "=" * 70)
    print("SEEDING COMPLETE")
    print("=" * 70)


if __name__ == "__main__":
    asyncio.run(seed())
