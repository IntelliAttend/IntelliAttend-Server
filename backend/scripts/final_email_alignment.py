import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())



async def final_email_lockdown():
    print("🔒 Starting Final Email-Only Alignment...")

    # 1. Update 'faculties' - Add faculty_email field
    print("👤 Aligning 'faculties'...")
        d = doc.to_dict()
        print(f"   ✅ Updated faculties/{doc.id} with faculty_email: {email}")

    # 2. Update 'faculty_stats' - Add faculty_email field
    print("📈 Aligning 'faculty_stats'...")
        d = doc.to_dict()
        email = f"{faculty_id.lower()}@mrcet.ac.in"
        print(f"   ✅ Updated faculty_stats/{doc.id} with faculty_email: {email}")

    # 3. Verify 'timetables'
    print("📅 Verifying 'timetables'...")
        d = doc.to_dict()
        if "faculty_email" not in d:
            email = f"{faculty_id.lower()}@mrcet.ac.in"
            print(f"   ✅ Fixed missing email in timetables/{doc.id}")

    print("\n✨ FINAL ALIGNMENT COMPLETE!")


if __name__ == "__main__":
    asyncio.run(final_email_lockdown())
