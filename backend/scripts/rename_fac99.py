import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())



async def rename_faculty():
    email = "fac99@mrcet.ac.in"
    new_name = "Sharabha Reddy"

    print(f"🔄 Renaming faculty {email} to {new_name}...")

    # 1. Update 'users' collection
    if user_doc.exists:
        print(f"✅ Updated 'users' collection for {email}")
    else:
        print(f"⚠️ User document for {email} not found in 'users' collection.")

    # 2. Update 'faculties' collection
    if faculty_doc.exists:
        print(f"✅ Updated 'faculties' collection for {email}")
    else:
        # Check 'faculty' (singular) as some parts of the system use it
        if alt_doc.exists:
            print(f"✅ Updated 'faculty' collection for {email}")
        else:
            print(f"⚠️ Faculty document for {email} not found in 'faculties' or 'faculty'.")

    # 3. Update 'timetable_views' (Cache) if it exists
    if view_doc.exists:
        print(f"✅ Updated 'timetable_views' cache for {email}")

    print("🏁 Rename operation complete.")


if __name__ == "__main__":
    asyncio.run(rename_faculty())
