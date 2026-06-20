import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())




async def cleanup_test_faculty():
    faculty_id = "FAC_TEST_99"
    print(f"🧹 CLEANING UP DATABASE FOR: {faculty_id}")
    print("=" * 40)

    try:
        # Delete from 'users' collection
        print("✅ Deleted from 'users' collection.")

        # Delete from 'faculty' collection
        print("✅ Deleted from 'faculty' collection.")

        # Delete from 'faculty_attendance' if any
        attendance_query = (
        )
        async for doc in attendance_query:
        print("✅ Deleted any existing attendance records.")

        print("\n✨ Database is now clean for a fresh registration.")

    except Exception as e:
        print(f"❌ Error during cleanup: {e}")


if __name__ == "__main__":
    asyncio.run(cleanup_test_faculty())
