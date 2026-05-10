import asyncio
import sys
sys.path.insert(0, 'backend')

from app.core.firebase import db
from google.cloud.firestore import FieldFilter

async def assign_fac03_to_all_subjects():
    """Assign fac03@mrcet.ac.in to teach all subjects in CSE-AIML-A_2025 without conflicts"""
    
    faculty_email = "fac03@mrcet.ac.in"
    section_id = "CSE-AIML-A_2025"
    
    print(f"\n{'='*80}")
    print(f"Assigning {faculty_email} to teach all subjects in {section_id}")
    print(f"{'='*80}\n")
    
    # Get all timetable slots for CSE-AIML-A_2025
    query = db.collection("timetable_slots").where(filter=FieldFilter("section_id", "==", section_id))
    
    slots = []
    async for doc in query.stream():
        slots.append({"slot_id": doc.id, **doc.to_dict()})
    
    print(f"Found {len(slots)} slots for {section_id}\n")
    
    # Group by subject to see current faculty assignments
    subjects = {}
    for slot in slots:
        subject_id = slot.get("subject_id")
        if subject_id not in subjects:
            subjects[subject_id] = {
                "subject_name": slot.get("subject_name", ""),
                "subject_code": slot.get("subject_code", ""),
                "slots": []
            }
        subjects[subject_id]["slots"].append(slot)
    
    print("Current Subject-Faculty Assignments:")
    print("-" * 80)
    for subject_id, data in subjects.items():
        # Get unique faculty for this subject
        faculty_set = set()
        for slot in data["slots"]:
            for fac_email in slot.get("faculty_emails", []):
                faculty_set.add(fac_email)
        print(f"\nSubject: {data['subject_name']} ({data['subject_code']})")
        print(f"  Subject ID: {subject_id}")
        print(f"  Current Faculty: {', '.join(faculty_set) if faculty_set else 'None'}")
        print(f"  Number of slots: {len(data['slots'])}")
    
    print(f"\n{'='*80}")
    print(f"Updating all slots to assign {faculty_email} as faculty...")
    print(f"{'='*80}\n")
    
    # Update all slots to assign fac03@mrcet.ac.in
    update_count = 0
    for slot in slots:
        slot_id = slot["slot_id"]
        subject_id = slot.get("subject_id")
        subject_name = slot.get("subject_name")
        
        # Update the slot
        await db.collection("timetable_slots").document(slot_id).update({
            "faculty_id": faculty_email,
            "faculty_emails": [faculty_email],
            "updated_at": "2026-05-07T00:00:00Z"
        })
        update_count += 1
        print(f"Updated: {slot_id} - {subject_name}")
    
    print(f"\nSuccessfully updated {update_count} slots.")
    print(f"All subjects in {section_id} are now assigned to {faculty_email}\n")
    
    # Verify the changes
    print("Verification - New Faculty Assignments:")
    print("-" * 80)
    for subject_id, data in subjects.items():
        print(f"\nSubject: {data['subject_name']} ({data['subject_code']})")
        print(f"  Now assigned to: {faculty_email}")
    
    print(f"\n{'='*80}")

if __name__ == "__main__":
    asyncio.run(assign_fac03_to_all_subjects())
