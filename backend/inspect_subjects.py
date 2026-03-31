import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db

async def inspect_subjects():
    print("🔍 Inspecting subjects and courses for fac99 context...")
    
    # Check subjects
    subjects_ref = db.collection("subjects")
    doc_v4 = await subjects_ref.document("SUB_TEST_V4").get()
    if doc_v4.exists:
        print(f"✅ Subject SUB_TEST_V4: {doc_v4.to_dict()}")
    else:
        print("❌ Subject SUB_TEST_V4 not found.")
        
    # Check if there's any subject with FSD
    print("📋 Searching for subjects with 'FSD' or 'AI'...")
    async for doc in subjects_ref.stream():
        data = doc.to_dict()
        name = data.get("name", "").upper()
        code = data.get("code", "").upper()
        if "FSD" in name or "FSD" in code or "AI" in name or "AI" in code:
            print(f"   - {doc.id}: {data}")

    # Check courses
    courses_ref = db.collection("courses")
    doc_fsd = await courses_ref.document("COURSE_FSD_fac99").get()
    if doc_fsd.exists:
        print(f"✅ Course COURSE_FSD_fac99: {doc_fsd.to_dict()}")
    else:
        print("❌ Course COURSE_FSD_fac99 not found.")
        
    # Search for courses
    print("📋 Searching for courses with 'FSD' or 'AI'...")
    async for doc in courses_ref.stream():
        data = doc.to_dict()
        name = data.get("name", "").upper()
        if "FSD" in name or "AI" in name:
            print(f"   - {doc.id}: {data}")

if __name__ == "__main__":
    asyncio.run(inspect_subjects())
