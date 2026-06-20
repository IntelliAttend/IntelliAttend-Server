
import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())


async def check_data():
    student_email = "23n31a6645@mrcet.ac.in"
    faculty_email = "fac03@mrcet.ac.in"
    
    print(f"🔍 Checking student profile: {student_email}")
    if student_doc.exists:
        print(f"✅ Student found: {student_doc.to_dict()}")
    else:
        print(f"❌ Student NOT found in Firestore!")

    print(f"\n🔍 Checking timetable slots for today...")
    # Today is Wednesday
    if not docs:
        print("❌ No Wednesday slots found!")
    for doc in docs:
        print(f"📅 Slot {doc.id}: {doc.to_dict()}")

if __name__ == "__main__":
    asyncio.run(check_data())
