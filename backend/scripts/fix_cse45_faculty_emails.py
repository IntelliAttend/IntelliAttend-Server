import asyncio
import os
import sys

sys.path.append(os.getcwd())



async def fix_cse45_faculty_emails():
    print("🔍 Finding all CSE-45 timetable slots...")


    if not docs:
        print("❌ No timetable slots found for CSE-45")
        return

    faculty_email = "fac03@mrcet.ac.in"
    updated_count = 0

    for doc in docs:
        data = doc.to_dict()
        
        print(f"   faculty_id: '{current_faculty}'")
        print(f"   faculty_emails: {current_emails}")

            "faculty_id": faculty_email,
            "faculty_emails": [faculty_email],
        })
        updated_count += 1
        print(f"   ✅ Updated to faculty_emails: ['{faculty_email}']")

    print(f"\n✅ Updated {updated_count} slots for CSE-45")
    print("🏁 Done!")


if __name__ == "__main__":
    asyncio.run(fix_cse45_faculty_emails())
