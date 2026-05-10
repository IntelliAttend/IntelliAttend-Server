import asyncio
import json
from google.cloud.firestore import FieldFilter
from app.core.firebase import db

async def inspect():
    print("--- Faculty (FAC03) ---")
    query = db.collection('faculty_profiles').where('email', '==', 'fac03@mrcet.ac.in')
    results = await query.get()
    for r in results:
        print(f"Profile found by email (ID: {r.id}):")
        data = r.to_dict()
        print(f"  department: {data.get('department')}")
        print(f"  section_id: {data.get('section_id', 'Not found in doc')}")
    
    # Check 'faculty' and 'faculties' collections
    fac_doc1 = await db.collection('faculties').document('FAC03').get()
    if fac_doc1.exists:
        print(f"Found in 'faculty' collection (ID: FAC03):")
        data = fac_doc1.to_dict()
        print(f"  department: {data.get('department')}")
        print(f"  section_id: {data.get('section_id', 'Not found in doc')}")
        
    fac_doc2 = await db.collection('faculties').document('FAC03').get()
    if fac_doc2.exists:
        print(f"Found in 'faculties' collection (ID: FAC03):")
        data = fac_doc2.to_dict()
        print(f"  department: {data.get('department')}")
        print(f"  section_id: {data.get('section_id', 'Not found in doc')}")

    print("\n--- Student (23N31A6645) ---")
    query = db.collection('students').where('email', '==', '23n31a6645@mrcet.ac.in')
    results = await query.get()
    for r in results:
        print(f"Student found by email (ID: {r.id}):")
        data = r.to_dict()
        print(f"  department: {data.get('department')}")
        print(f"  section_id: {data.get('section_id', 'Not found in doc')}")

    print("\n--- Classroom (CSE-45) ---")
    room_doc = await db.collection('classrooms').document('CSE-45').get()
    if room_doc.exists:
        print(f"Classroom found (ID: CSE-45):")
        data = room_doc.to_dict()
        print(f"  department: {data.get('department', 'Not found in doc')}")
        print(f"  section_id: {data.get('section_id', 'Not found in doc')}")
        
    print("\n--- Schedule Links ---")
    # Check timetable_slots for faculty
    slots = await db.collection('timetable_slots').where(filter=FieldFilter("faculty_id", "in", ["FAC03", "fac03@mrcet.ac.in"])).get()
    if slots:
        print(f"Found {len(slots)} timetable_slots for Faculty FAC03:")
        for s in slots:
            print(f"  Slot ID: {s.id} - {s.to_dict()}")
    else:
        print("No timetable_slots found for Faculty FAC03")

    # Check timetable_slots for classroom
    slots = await db.collection('timetable_slots').where(filter=FieldFilter("classroom_id", "==", "CSE-45")).get()
    if slots:
        print(f"Found {len(slots)} timetable_slots for Classroom CSE-45:")
        for s in slots:
            print(f"  Slot ID: {s.id} - {s.to_dict()}")
    else:
        print("No timetable_slots found for Classroom CSE-45")
        
    # Check timetable_slots for student's section (assuming SEC_REALTIME_TEST from previous run)
    slots = await db.collection('timetable_slots').where(filter=FieldFilter("section_id", "==", "SEC_REALTIME_TEST")).get()
    if slots:
        print(f"Found {len(slots)} timetable_slots for Section SEC_REALTIME_TEST:")
        for s in slots:
            print(f"  Slot ID: {s.id} - {s.to_dict()}")
    else:
        print("No timetable_slots found for Section SEC_REALTIME_TEST")

    # Check timetables collection for faculty
    tts = await db.collection('timetable_slots').where(filter=FieldFilter("faculty_id", "==", "FAC03")).get()
    if tts:
        print(f"Found {len(tts)} timetables for Faculty FAC03:")
        for t in tts:
            print(f"  Timetable ID: {t.id} - {t.to_dict()}")

if __name__ == "__main__":
    asyncio.run(inspect())
