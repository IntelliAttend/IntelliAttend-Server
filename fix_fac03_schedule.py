import asyncio
import sys
from google.cloud.firestore import FieldFilter

sys.path.insert(0, 'backend')
from app.core.firebase import db

async def fix_fac03_schedule():
    """Remove fac03 from CSE-AIML-B_2025, keep only CSE-AIML-A_2025"""
    
    faculty_email = "fac03@mrcet.ac.in"
    
    print(f"\n{'='*80}")
    print(f"Fixing schedule for {faculty_email}")
    print(f"Removing from CSE-AIML-B_2025, keeping only CSE-AIML-A_2025")
    print(f"{'='*80}\n")
    
    # Get all slots where fac03 is assigned
    query = db.collection("timetable_slots").where(
        filter=FieldFilter("faculty_emails", "array_contains", faculty_email)
    )
    
    slots = []
    async for doc in query.stream():
        slots.append({"slot_id": doc.id, **doc.to_dict()})
    
    print(f"Found {len(slots)} total slots with {faculty_email}\n")
    
    # Separate slots by section
    aiml_a_slots = []
    aiml_b_slots = []
    other_slots = []
    
    for slot in slots:
        section_id = slot.get("section_id", "")
        if "CSE-AIML-A" in section_id:
            aiml_a_slots.append(slot)
        elif "CSE-AIML-B" in section_id:
            aiml_b_slots.append(slot)
        else:
            other_slots.append(slot)
    
    print(f"Slots in CSE-AIML-A: {len(aiml_a_slots)}")
    print(f"Slots in CSE-AIML-B: {len(aiml_b_slots)}")
    print(f"Other slots: {len(other_slots)}\n")
    
    # For CSE-AIML-B slots, we need to remove fac03 and restore original faculty
    # First, let's see what subjects these are
    print("CSE-AIML-B Slots to fix:")
    print("-" * 80)
    for slot in aiml_b_slots:
        print(f"  {slot['slot_id']}: {slot.get('subject_name')} - {slot.get('day_of_week')} P{slot.get('period')}")
    
    # We need to restore original faculty for CSE-AIML-B
    # Let's assign them back to the original faculty (from seed data)
    # Based on earlier data: ms_sk_mubeen_taj@mrcet.ac.in was teaching R22A0519 for CSE-AIML-B
    
    print(f"\n{'='*80}")
    print("Restoring original faculty for CSE-AIML-B slots...")
    print(f"{'='*80}\n")
    
    # Original faculty mapping for CSE-AIML-B (from seed data)
    # R22A0519 (Scripting Languages) - ms_sk_mubeen_taj@mrcet.ac.in
    original_faculty = {
        "R22A0519": "ms_sk_mubeen_taj@mrcet.ac.in"
    }
    
    restore_count = 0
    for slot in aiml_b_slots:
        slot_id = slot["slot_id"]
        subject_id = slot.get("subject_id")
        original_email = original_faculty.get(subject_id, "ms_sk_mubeen_taj@mrcet.ac.in")
        
        # Get original faculty name for logging
        faculty_doc = await db.collection("faculties").document(original_email).get()
        faculty_name = original_email
        if faculty_doc.exists:
            faculty_name = faculty_doc.to_dict().get("name", original_email)
        
        # Update the slot to remove fac03 and restore original
        await db.collection("timetable_slots").document(slot_id).update({
            "faculty_id": original_email,
            "faculty_emails": [original_email],
            "updated_at": "2026-05-07T00:00:00Z"
        })
        
        print(f"Restored: {slot_id}")
        print(f"  Subject: {slot.get('subject_name')}")
        print(f"  Restored to: {faculty_name} ({original_email})\n")
        restore_count += 1
    
    print(f"Successfully restored {restore_count} slots to original faculty.\n")
    
    # Verify final schedule
    print(f"{'='*80}")
    print("FINAL VERIFICATION - fac03 schedule (should be CSE-AIML-A only)")
    print(f"{'='*80}\n")
    
    query = db.collection("timetable_slots").where(
        filter=FieldFilter("faculty_emails", "array_contains", faculty_email)
    )
    
    final_slots = []
    async for doc in query.stream():
        final_slots.append(doc.to_dict())
    
    # Group by section
    sections = {}
    for slot in final_slots:
        section = slot.get("section_id", "Unknown")
        if section not in sections:
            sections[section] = 0
        sections[section] += 1
    
    print("Slots by section:")
    for section, count in sections.items():
        print(f"  {section}: {count} slots")
    
    if len(sections) == 1 and "CSE-AIML-A_2025" in sections:
        print("\n✓ SUCCESS: fac03 is now assigned ONLY to CSE-AIML-A_2025")
    else:
        print("\n✗ WARNING: fac03 still has assignments in other sections")
    
    print(f"\n{'='*80}")

if __name__ == "__main__":
    asyncio.run(fix_fac03_schedule())
