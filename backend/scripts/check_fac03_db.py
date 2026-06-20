import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())



async def check_emails():
    print("🔬 Checking 'timetables' for 'faculty_email' field...")
        print(f"  Timetable Doc: {doc.to_dict()}")

    print("\n🔬 Checking 'active_sessions' for 'faculty_email' field...")
        print(f"  Session Doc: {doc.to_dict()}")


if __name__ == "__main__":
    asyncio.run(check_emails())
