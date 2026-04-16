import asyncio
import os
import sys

# Add project root to path to ensure imports work correctly
sys.path.append(os.getcwd())

# Import the core database and student service
from app.services.student_service import StudentService


async def fetch_student(roll_number: str):
    print(f"\n🔍 Fetching data for Roll Number: {roll_number.upper()}...")
    print("-" * 50)

    try:
        # Call the unified service used by the mobile app
        profile = await StudentService.get_full_profile(roll_number)

        if "error" in profile:
            print(f"❌ Error: {profile['error']}")
            return

        # Display Section Details
        section = profile.get("section_details", {})
        print(f"👤 Name: {profile.get('name', 'N/A')}")
        print(f"📧 Email: {profile.get('college_email') or profile.get('email', 'N/A')}")
        print(f"🎓 Branch: {profile.get('branch', 'N/A')}")
        print(
            f"📅 Year/Sem: {profile.get('year_of_study', 'N/A')} / {profile.get('semester', 'N/A')}"
        )
        print(
            f"🏫 Section: {section.get('section_name', 'N/A')} (ID: {profile.get('section_id', 'N/A')})"
        )
        print(f"📍 Primary Classroom: {profile.get('primary_classroom', 'N/A')}")

        print("\n👨‍👩‍👦 Emergency/Guardian Info:")
        print(f"   Name: {profile.get('guardian_name') or profile.get('parent_name', 'N/A')}")
        print(f"   Phone: {profile.get('guardian_phone') or profile.get('parent_phone', 'N/A')}")

        # Display Schedule
        schedule = profile.get("today_schedule", [])
        print(f"\n📅 Today's Schedule ({len(schedule)} sessions):")
        if not schedule:
            print("   No classes scheduled for today.")
        for slot in schedule:
            print(
                f"   [{slot['start_time']} - {slot['end_time']}] {slot['subject']} in {slot['room']} ({slot['faculty']})"
            )

        # Ongoing Class
        ongoing = profile.get("ongoing_class")
        if ongoing:
            print(f"\n📡 Status: Currently in {ongoing['subject']} at {ongoing['room']}")
        else:
            print("\n📡 Status: No active class session currently.")

        # Full Data dump if requested
        import json

        print("\n📦 RAW DATABASE DATA:")
        print(json.dumps(profile, indent=2, default=str))

    except Exception as e:
        print(f"💥 Fatal Error: {str(e)}")


if __name__ == "__main__":
    # You can change the roll number here or pass it via command line
    target_roll = sys.argv[1] if len(sys.argv) > 1 else "23n31a6645"
    asyncio.run(fetch_student(target_roll))
