
import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db

async def check_student():
    student_email = "23n31a6645@mrcet.ac.in"
    print(f"🔍 Checking student profile: {student_email}")
    doc = await db.collection("students").document(student_email).get()
    if doc.exists:
        data = doc.to_dict()
        print(f"✅ Student data: {data}")
        section_id = data.get('section_id')
        print(f"📌 Section ID: {section_id}")
        
        if section_id:
            print(f"🔍 Checking slots for section: {section_id}")
            slots = await db.collection("timetable_slots").where("section_id", "==", section_id).where("day_of_week", "==", "Wednesday").get()
            print(f"📅 Found {len(slots)} slots for today.")
            for s in slots:
                print(f" - {s.id}: {s.to_dict()}")
        else:
            print("❌ Student has no section_id assigned!")
    else:
        print(f"❌ Student {student_email} NOT FOUND!")

if __name__ == "__main__":
    asyncio.run(check_student())
