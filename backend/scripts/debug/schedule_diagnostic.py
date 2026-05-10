import asyncio
import os
import sys
from datetime import datetime

# Add backend to path
sys.path.append(os.getcwd())

async def deep_diagnostic():
    from app.core.firebase import db
    email = "23n31a6645@mrcet.ac.in"
    
    print(f"🔍 DIAGNOSTIC FOR: {email}")
    
    # 1. Check Collections
    user_doc = await db.collection("users").document(email).get()
    student_doc = await db.collection("students").document(email).get()
    profile_doc = await db.collection("student_profiles").document(email).get()
    
    u_sid = user_doc.to_dict().get('section_id') if user_doc.exists else "MISSING"
    s_sid = student_doc.to_dict().get('section_id') if student_doc.exists else "MISSING"
    p_sid = profile_doc.to_dict().get('section_id') if profile_doc.exists else "MISSING"
    
    print(f"--- Section ID Mismatch Check ---")
    print(f"Users Collection SID:    {u_sid}")
    print(f"Students Collection SID: {s_sid}")
    print(f"Profiles Collection SID: {p_sid}")

    # 2. Check Timetable Slots for THESE sections
    sections_to_check = {u_sid, s_sid, p_sid} - {"MISSING", None}
    print(f"\n--- Timetable Check for Sections: {sections_to_check} ---")
    
    for sid in sections_to_check:
        slots = await db.collection("timetable_slots").where("section_id", "==", sid).get()
        print(f"Section '{sid}': {len(slots)} slots found in database.")
        if len(slots) > 0:
            # Show a sample slot to verify day/time
            sample = slots[0].to_dict()
            print(f"  Sample Slot: {sample.get('subject_name')} | Day: {sample.get('day_of_week')}")

    # 3. List TOP 5 Active Sections in Timetable (to see what is actually working)
    print("\n--- Valid Active Sections in Database ---")
    active_slots = await db.collection("timetable_slots").limit(10).get()
    active_sids = set()
    for slot in active_slots:
        active_sids.add(slot.data().get('section_id'))
    print(f"Active SIDs found in slots: {active_sids}")

if __name__ == "__main__":
    asyncio.run(deep_diagnostic())
