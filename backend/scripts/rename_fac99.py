import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db

async def rename_faculty():
    email = "fac99@mrcet.ac.in"
    new_name = "Sharabha Reddy"
    
    print(f"🔄 Renaming faculty {email} to {new_name}...")

    # 1. Update 'users' collection
    user_ref = db.collection("users").document(email)
    user_doc = await user_ref.get()
    if user_doc.exists:
        await user_ref.update({"full_name": new_name, "name": new_name})
        print(f"✅ Updated 'users' collection for {email}")
    else:
        print(f"⚠️ User document for {email} not found in 'users' collection.")

    # 2. Update 'faculties' collection
    faculty_ref = db.collection("faculties").document(email)
    faculty_doc = await faculty_ref.get()
    if faculty_doc.exists:
        await faculty_ref.update({"name": new_name})
        print(f"✅ Updated 'faculties' collection for {email}")
    else:
        # Check 'faculty' (singular) as some parts of the system use it
        alt_ref = db.collection("faculty").document(email)
        alt_doc = await alt_ref.get()
        if alt_doc.exists:
            await alt_ref.update({"name": new_name})
            print(f"✅ Updated 'faculty' collection for {email}")
        else:
            print(f"⚠️ Faculty document for {email} not found in 'faculties' or 'faculty'.")

    # 3. Update 'timetable_views' (Cache) if it exists
    view_ref = db.collection("timetable_views").document(email)
    view_doc = await view_ref.get()
    if view_doc.exists:
        await view_ref.update({"name": new_name})
        print(f"✅ Updated 'timetable_views' cache for {email}")

    print("🏁 Rename operation complete.")

if __name__ == "__main__":
    asyncio.run(rename_faculty())
