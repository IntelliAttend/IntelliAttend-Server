import asyncio
from google.cloud.firestore import FieldFilter
from app.core.firebase import db

async def fetch_refs():
    # 1. Get student's section_id
    student_query = db.collection("students").where("email", "==", "23n31a6645@mrcet.ac.in").limit(1)
    student_doc = None
    async for doc in student_query.stream():
        student_doc = doc.to_dict()
        student_doc["id"] = doc.id
        break
    if not student_doc:
        print("Student not found, checking users collection...")
        user_doc = db.collection("users").document("23n31a6645@mrcet.ac.in").get()
        if user_doc.exists:
            print(f"User data: {user_doc.to_dict()}")
        else:
            print("Student user not found either")
        return
    
    section_id = student_doc.get("section_id")
    print(f"Student section_id: {section_id}")
    
    # 2. Get faculty's existing Friday class to reuse subject/classroom
    faculty_query = (
        db.collection("timetable_slots")
        .where(filter=FieldFilter("faculty_emails", "array_contains", "fac03@mrcet.ac.in"))
        .where(filter=FieldFilter("day_of_week", "==", "Friday"))
        .limit(1)
    )
    slot_doc = None
    async for doc in faculty_query.stream():
        slot_doc = doc.to_dict()
        slot_doc["id"] = doc.id
        break
    
    if slot_doc:
        print(f"Existing faculty slot: {slot_doc}")
        subject_id = slot_doc.get("subject_id")
        classroom_id = slot_doc.get("classroom_id")
    else:
        print("No existing Friday slot for faculty, fetching default subject/classroom...")
        # Fetch a subject
        subject_query = db.collection("subjects").limit(1)
        async for doc in subject_query.stream():
            subject_id = doc.id
            print(f"Using subject_id: {subject_id}")
            break
        # Fetch a classroom with smartboard
        room_query = db.collection("rooms").where("smartboard_id", "!=", None).limit(1)
        async for doc in room_query.stream():
            classroom_id = doc.id
            print(f"Using classroom_id: {classroom_id} (smartboard_id: {doc.to_dict().get('smartboard_id')})")
            break
    
    print(f"\nRefs summary:\nsection_id={section_id}\nsubject_id={subject_id}\nclassroom_id={classroom_id}")
    return section_id, subject_id, classroom_id

if __name__ == "__main__":
    asyncio.run(fetch_refs())
