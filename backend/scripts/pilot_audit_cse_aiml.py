"""
Pilot Program Audit — CSE AIML Sections A-E

Queries Firestore to get:
1. Section documents for CSE_AIML_A through CSE_AIML_E
2. Student count per section
3. Faculty assigned per section
4. Current timetable slots per section

Usage:
    cd backend
    python -m scripts.pilot_audit_cse_aiml
"""

import asyncio
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


SECTION_NAMES = ["CSE_AIML_A", "CSE_AIML_B", "CSE_AIML_C", "CSE_AIML_D", "CSE_AIML_E"]


async def audit_sections():
    print("=" * 70)
    print("PILOT PROGRAM AUDIT — CSE AIML Sections A-E")
    print("=" * 70)

    # Step 1: Check section documents exist
    print("\n[1] SECTION DOCUMENTS")
    print("-" * 70)
    for section_name in SECTION_NAMES:
        if doc.exists:
            data = doc.to_dict()
            print(f"  ✅ {section_name}: exists")
        else:
            print(f"  ❌ {section_name}: NOT FOUND")

    # Step 2: Count students per section
    print("\n[2] STUDENT COUNTS PER SECTION")
    print("-" * 70)
    for section_name in SECTION_NAMES:
        )
        print(f"  {section_name}: {count_result[0][0].value} students")

    # Also check if students are stored by email as doc ID
    print("\n[3] STUDENT DETAIL SAMPLE (first 3 per section)")
    print("-" * 70)
    for section_name in SECTION_NAMES:
        )
        print(f"\n  {section_name}:")
        if docs:
            for doc in docs:
                data = doc.to_dict()
        else:
            print("    (no students found)")

    # Step 3: Check timetable slots per section
    print("\n[4] TIMETABLE SLOTS PER SECTION")
    print("-" * 70)
    for section_name in SECTION_NAMES:
        )
        print(f"  {section_name}: {len(docs)} slots")
        if docs:
            first = docs[0].to_dict()

    # Step 4: Check faculty assigned to these sections
    print("\n[5] FACULTY ASSIGNED (via timetable_slots)")
    print("-" * 70)
    all_faculty = set()
    for section_name in SECTION_NAMES:
        )
        section_faculty = set()
        for doc in docs:
            data = doc.to_dict()
                for f in data["faculty_ids"]:
                for f in data["faculty_emails"]:
        print(f"  {section_name}: {len(section_faculty)} faculty → {', '.join(sorted(section_faculty)) or '(none)'}")

    print(f"\n  Total unique faculty across all 5 sections: {len(all_faculty)}")
    print(f"  Faculty list: {', '.join(sorted(all_faculty))}")

    # Step 5: Check smartboards for these sections
    print("\n[6] SMARTBOARDS / CLASSROOMS")
    print("-" * 70)
    for section_name in SECTION_NAMES:
        # Find classrooms used by this section's slots
        )
        classrooms = set()
        for doc in docs:
            data = doc.to_dict()
        print(f"  {section_name}: {len(classrooms)} classrooms → {', '.join(sorted(classrooms)) or '(none assigned)'}")

    # Step 6: Check ActiveSessions (any currently active?)
    print("\n[7] ACTIVE SESSIONS (currently running)")
    print("-" * 70)
    )
    if docs:
        for doc in docs:
            data = doc.to_dict()
            if sec in SECTION_NAMES:
    else:
        print("  No active sessions")

    print("\n" + "=" * 70)
    print("AUDIT COMPLETE")
    print("=" * 70)


if __name__ == "__main__":
    asyncio.run(audit_sections())
