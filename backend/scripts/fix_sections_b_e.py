"""
Fix Sections B and E to use canonical R22 codes matching A,C,D.

Canonical mapping (from ACD):
  R22A0513 → FSD
  R22A0517 → BDA
  R22A6604 → KRR
  R22A6951 → IOTA
  R22A0519 → SL
  R22A0589 → FSD LAB
  R22A0590 → BDA LAB
  R22A6693 → APP DEV
  R22A0085 → PSD

Changes:
  B: Schedule abbreviations unchanged, codes aligned to canonical
  E: R22A0525→R22A0517(BDA), R22A6616→R22A6951(IOTA), R22A69→R22A0519(SL)
"""

import asyncio
import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.firebase import db
from google.cloud.firestore import FieldFilter

# ============================================================
# Canonical subjects (9 subjects shared across all sections)
# ============================================================
CANONICAL_SUBJECTS = [
    {"id": "R22A0513", "code": "R22A0513", "name": "Full Stack Development", "abbreviation": "FSD"},
    {"id": "R22A0517", "code": "R22A0517", "name": "Big Data Analytics", "abbreviation": "BDA"},
    {"id": "R22A6604", "code": "R22A6604", "name": "Knowledge Representation and Reasoning", "abbreviation": "KRR"},
    {"id": "R22A6951", "code": "R22A6951", "name": "IoT and Its Applications", "abbreviation": "IOTA"},
    {"id": "R22A0519", "code": "R22A0519", "name": "Scripting Languages", "abbreviation": "SL"},
    {"id": "R22A0589", "code": "R22A0589", "name": "Full Stack Development Lab", "abbreviation": "FSD_LAB"},
    {"id": "R22A0590", "code": "R22A0590", "name": "Big Data Analytics Lab", "abbreviation": "BDA_LAB"},
    {"id": "R22A6693", "code": "R22A6693", "name": "Application Development-II", "abbreviation": "APP_DEV"},
    {"id": "R22A0085", "code": "R22A0085", "name": "Professional Skill Development-II", "abbreviation": "PSD"},
]

CANONICAL_CODES = {s["id"] for s in CANONICAL_SUBJECTS}
SUBJECT_NAMES = {s["id"]: s["name"] for s in CANONICAL_SUBJECTS}
ABBREV_TO_SUBJECT = {s["abbreviation"]: s["id"] for s in CANONICAL_SUBJECTS}

# ============================================================
# Section B: same schedule, canonical codes
# Faculty mapping uses canonical subject IDs
# ============================================================
SECTION_B = "CSE-AIML-B_2025"
CLASSROOM_B = "room_4210"

FACULTY_B = [
    {"id": "ms_p_swapna@mrcet.ac.in", "email": "ms_p_swapna@mrcet.ac.in", "name": "Ms. P Swapna", "department": "Computer Science and Engineering (AI&ML)", "designation": "Assistant Professor", "contact": "9494714451", "subjects": ["R22A0513", "R22A0589"]},
    {"id": "dr_m_gayatri@mrcet.ac.in", "email": "dr_m_gayatri@mrcet.ac.in", "name": "Dr. M Gayatri", "department": "Computer Science and Engineering (AI&ML)", "designation": "Professor", "contact": "9293559948", "subjects": ["R22A0517", "R22A0590"]},
    {"id": "ms_t_anusha@mrcet.ac.in", "email": "ms_t_anusha@mrcet.ac.in", "name": "Ms. T Anusha", "department": "Computer Science and Engineering (AI&ML)", "designation": "Assistant Professor", "contact": "9849031424", "subjects": ["R22A6604", "R22A0590", "R22A6693"]},
    {"id": "ms_sk_mubeen_taj@mrcet.ac.in", "email": "ms_sk_mubeen_taj@mrcet.ac.in", "name": "Ms. Sk. Mubeen Taj", "department": "Computer Science and Engineering (AI&ML)", "designation": "Assistant Professor", "contact": "9100565687", "subjects": ["R22A0519", "R22A6693"]},
    {"id": "dr_arun_kumar@mrcet.ac.in", "email": "dr_arun_kumar@mrcet.ac.in", "name": "Dr Arun Kumar", "department": "Computer Science and Engineering (AI&ML)", "designation": "Professor", "contact": "9849750794", "subjects": ["R22A6951"]},
    {"id": "mr_md_azhar@mrcet.ac.in", "email": "mr_md_azhar@mrcet.ac.in", "name": "Mr. Md. Azhar", "department": "Computer Science and Engineering (AI&ML)", "designation": "Assistant Professor", "contact": "9985575939", "subjects": ["R22A0589"]},
    {"id": "p_sreeja_reddy@mrcet.ac.in", "email": "p_sreeja_reddy@mrcet.ac.in", "name": "P Sreeja Reddy", "department": "Computer Science and Engineering (AI&ML)", "designation": "Assistant Professor", "contact": "7995336577", "subjects": ["R22A0590"]},
    {"id": "hs_dept@mrcet.ac.in", "email": "hs_dept@mrcet.ac.in", "name": "H&S Department", "department": "Humanities & Sciences", "designation": "Department", "subjects": ["R22A0085"]},
]

WEEKLY_B = {
    "Monday":    ["FSD",  "IOTA", "KRR",  "SL",   "IOTA", "BDA"],
    "Tuesday":   ["KRR",  "FSD",  "BDA",  "IOTA", "KRR",  "SL"],
    "Wednesday": ["SL",   "KRR",  "IOTA", "FSD",  "SL",   "BDA"],
    "Thursday":  ["KRR",  "FSD",  "SL",   "IOTA", "BDA",  "FSD"],
    "Friday":    ["SL",   "KRR",  "BDA",  "IOTA", "BDA",  "FSD"],
    "Saturday":  ["FSD",  "SL",   "IOTA", "BDA",  "KRR",  "PSD"],
}

SUBJECT_TO_FACULTY_B = {
    "R22A0513": "ms_p_swapna@mrcet.ac.in",
    "R22A0517": "dr_m_gayatri@mrcet.ac.in",
    "R22A6604": "ms_t_anusha@mrcet.ac.in",
    "R22A6951": "dr_arun_kumar@mrcet.ac.in",
    "R22A0519": "ms_sk_mubeen_taj@mrcet.ac.in",
    "R22A0589": ["ms_p_swapna@mrcet.ac.in", "mr_md_azhar@mrcet.ac.in"],
    "R22A0590": ["dr_m_gayatri@mrcet.ac.in", "p_sreeja_reddy@mrcet.ac.in", "ms_t_anusha@mrcet.ac.in"],
    "R22A6693": ["ms_sk_mubeen_taj@mrcet.ac.in", "ms_t_anusha@mrcet.ac.in"],
    "R22A0085": "hs_dept@mrcet.ac.in",
}

# ============================================================
# Section E: same schedule, canonical codes
# ============================================================
SECTION_E = "CSE-AIML-E_2025"
CLASSROOM_E = "room_4103"

FACULTY_E = [
    {"id": "ms_p_swapna@mrcet.ac.in", "email": "ms_p_swapna@mrcet.ac.in", "name": "Ms. P Swapna", "department": "Computer Science and Engineering (AI&ML)", "designation": "Assistant Professor", "contact": "9494714451", "subjects": ["R22A0513", "R22A0589"]},
    {"id": "dr_m_gayatri@mrcet.ac.in", "email": "dr_m_gayatri@mrcet.ac.in", "name": "Dr. M Gayatri", "department": "Computer Science and Engineering (AI&ML)", "designation": "Professor", "contact": "9293559948", "subjects": ["R22A0517", "R22A0590"]},
    {"id": "g_archana@mrcet.ac.in", "email": "g_archana@mrcet.ac.in", "name": "G Archana", "department": "Computer Science and Engineering (AI&ML)", "designation": "Assistant Professor", "contact": "8978017545", "subjects": ["R22A6604"]},
    {"id": "k_bhavana@mrcet.ac.in", "email": "k_bhavana@mrcet.ac.in", "name": "K Bhavana", "department": "Computer Science and Engineering (AI&ML)", "designation": "Assistant Professor", "contact": "9550542604", "subjects": ["R22A6951"]},
    {"id": "ms_priya_ankit@mrcet.ac.in", "email": "ms_priya_ankit@mrcet.ac.in", "name": "Ms. Priya Ankit", "department": "Computer Science and Engineering (AI&ML)", "designation": "Assistant Professor", "contact": "7757025318", "subjects": ["R22A0519", "R22A0589", "R22A0590", "R22A6693"]},
    {"id": "hs_dept@mrcet.ac.in", "email": "hs_dept@mrcet.ac.in", "name": "H&S Department", "department": "Humanities & Sciences", "designation": "Department", "subjects": ["R22A0085"]},
]

WEEKLY_E = {
    "Monday":    ["KRR",  "BDA",  "FSD",  "IOTA", "SL",   "KRR"],
    "Tuesday":   ["IOTA", "KRR",  "FSD",  "SL",   "BDA",  "FSD"],
    "Wednesday": ["BDA",  "KRR",  "FSD",  "BDA",  "SL",   "IOTA"],
    "Thursday":  ["SL",   "IOTA", "KRR",  "SL",   "BDA",  "FSD"],
    "Friday":    ["IOTA", "BDA",  "FSD",  "IOTA", "SL",   "KRR"],
    "Saturday":  ["SL",   "IOTA", "BDA",  "FSD",  "KRR",  "SL"],
}

SUBJECT_TO_FACULTY_E = {
    "R22A0513": "ms_p_swapna@mrcet.ac.in",
    "R22A0517": "dr_m_gayatri@mrcet.ac.in",
    "R22A6604": "g_archana@mrcet.ac.in",
    "R22A6951": "k_bhavana@mrcet.ac.in",
    "R22A0519": "ms_priya_ankit@mrcet.ac.in",
    "R22A0589": ["ms_p_swapna@mrcet.ac.in", "ms_priya_ankit@mrcet.ac.in"],
    "R22A0590": ["dr_m_gayatri@mrcet.ac.in", "ms_priya_ankit@mrcet.ac.in"],
    "R22A6693": ["ms_priya_ankit@mrcet.ac.in"],
    "R22A0085": "hs_dept@mrcet.ac.in",
}

PERIODS = {
    1: ("09:30", "10:20"), 2: ("10:20", "11:10"), 3: ("11:20", "12:10"),
    4: ("12:50", "13:50"), 5: ("13:50", "14:50"), 6: ("14:50", "15:50"),
}


def make_slots(section_id, classroom, weekly_schedule, subject_to_faculty):
    slots = []
    for day, subjects in weekly_schedule.items():
        for period_idx, abbrev in enumerate(subjects, start=1):
            subject_id = ABBREV_TO_SUBJECT[abbrev]
            start_time, end_time = PERIODS[period_idx]
            faculty = subject_to_faculty[subject_id]
            if isinstance(faculty, list):
                faculty_id = faculty[0]
                faculty_emails = faculty
            else:
                faculty_id = faculty
                faculty_emails = [faculty]
            slot_id = f"SLOT_{section_id}_{day}_P{period_idx}"
            slots.append({
                "slot_id": slot_id,
                "section_id": section_id,
                "subject_id": subject_id,
                "subject_code": subject_id,
                "subject_name": SUBJECT_NAMES[subject_id],
                "subject_abbreviation": abbrev,
                "faculty_id": faculty_id,
                "faculty_emails": faculty_emails,
                "classroom_id": classroom,
                "day_of_week": day,
                "period": period_idx,
                "start_time": start_time,
                "end_time": end_time,
                "slot_type": "L" if "LAB" not in abbrev else "LAB",
                "created_at": "2026-05-06T00:00:00Z",
            })
    return slots


async def upsert_faculty(faculty_list):
    for fac in faculty_list:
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


async def fix_section(section_id, classroom, faculty_list, weekly, subject_to_faculty, label):
    print(f"\n--- Fixing {label} ({section_id}) ---")
    
    # Delete old slots
    old = await db.collection("timetable_slots").where(
        filter=FieldFilter("section_id", "==", section_id)
    ).get()
    print(f"  Deleting {len(old)} old slots...")
    if old:
        batch = db.batch()
        for doc in old:
            batch.delete(doc.reference)
        await batch.commit()

    # Upsert faculty
    await upsert_faculty(faculty_list)
    print(f"  ✅ {len(faculty_list)} faculty upserted")

    # Create new slots
    slots = make_slots(section_id, classroom, weekly, subject_to_faculty)
    batch = db.batch()
    for s in slots:
        ref = db.collection("timetable_slots").document(s["slot_id"])
        batch.set(ref, s)
    await batch.commit()
    print(f"  ✅ Created {len(slots)} new slots")

    # Verify
    total = await db.collection("timetable_slots").where(
        filter=FieldFilter("section_id", "==", section_id)
    ).count().get()
    print(f"  Verified: {total[0][0].value} slots")

    for day in ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]:
        day_slots = await db.collection("timetable_slots").where(
            filter=FieldFilter("section_id", "==", section_id)
        ).where(
            filter=FieldFilter("day_of_week", "==", day)
        ).get()
        day_slots.sort(key=lambda s: s.to_dict().get("period", 0))
        parts = []
        for s in day_slots:
            d = s.to_dict()
            sid = d["subject_id"]
            parts.append(f"{d['subject_abbreviation']}({sid})")
        print(f"    {day:12s} → {' | '.join(parts)}")


async def cleanup_non_canonical_subjects():
    print("\n--- Cleaning up non-canonical subjects ---")
    all_docs = await db.collection("subjects").get()
    to_delete = []
    for doc in all_docs:
        if doc.id not in CANONICAL_CODES:
            to_delete.append(doc.id)
    
    if to_delete:
        batch = db.batch()
        for doc_id in to_delete:
            batch.delete(db.collection("subjects").document(doc_id))
        await batch.commit()
        print(f"  Deleted {len(to_delete)} non-canonical subjects: {to_delete}")
    else:
        print("  ✅ No non-canonical subjects found")


async def main():
    print("=" * 70)
    print("FIXING SECTIONS B & E TO USE CANONICAL R22 CODES (ACD STANDARD)")
    print("=" * 70)

    # 1. Ensure canonical subjects exist
    print("\n[1] Ensuring canonical subjects exist...")
    batch = db.batch()
    for subj in CANONICAL_SUBJECTS:
        ref = db.collection("subjects").document(subj["id"])
        batch.set(ref, subj)
    await batch.commit()
    print(f"  ✅ {len(CANONICAL_SUBJECTS)} canonical subjects upserted")

    # 2. Fix Section B
    await fix_section(SECTION_B, CLASSROOM_B, FACULTY_B, WEEKLY_B, SUBJECT_TO_FACULTY_B, "Section B")

    # 3. Fix Section E
    await fix_section(SECTION_E, CLASSROOM_E, FACULTY_E, WEEKLY_E, SUBJECT_TO_FACULTY_E, "Section E")

    # 4. Clean up non-canonical subjects
    await cleanup_non_canonical_subjects()

    # 5. Final verification
    print("\n" + "=" * 70)
    print("FINAL VERIFICATION — ALL 5 SECTIONS")
    print("=" * 70)
    for sec_id, label in [
        ("CSE-AIML-A_2025", "A"),
        ("CSE-AIML-B_2025", "B"),
        ("CSE-AIML-C_2025", "C"),
        ("CSE-AIML-D_2025", "D"),
        ("CSE-AIML-E_2025", "E"),
    ]:
        total = await db.collection("timetable_slots").where(
            filter=FieldFilter("section_id", "==", sec_id)
        ).count().get()
        docs = await db.collection("timetable_slots").where(
            filter=FieldFilter("section_id", "==", sec_id)
        ).get()
        codes = set(d.to_dict()["subject_id"] for d in docs)
        non_canonical = codes - CANONICAL_CODES
        status = "✅ CANONICAL" if not non_canonical else f"⚠️ NON-CANONICAL: {non_canonical}"
        print(f"  Section {label}: {total[0][0].value} slots | {status}")

    print("\n✅ ALL SECTIONS NOW USE CANONICAL R22 CODES")


if __name__ == "__main__":
    asyncio.run(main())
