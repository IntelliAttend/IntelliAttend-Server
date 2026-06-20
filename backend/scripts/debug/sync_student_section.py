import asyncio
import os
import sys

# Add backend to path
sys.path.append(os.getcwd())

async def sync_student_section():
    email = "23n31a6645@mrcet.ac.in"
    target_sid = "CSE_A_2025"
    
    print(f"🔄 SYNCING SECTION ID TO '{target_sid}' for {email}")
    
    collections = ["users", "students", "student_profiles"]
    for coll in collections:
        if doc.exists:
            print(f"✅ Updated {coll}")
        else:
            print(f"⚠️ Collection {coll} doc not found.")

if __name__ == "__main__":
    asyncio.run(sync_student_section())
