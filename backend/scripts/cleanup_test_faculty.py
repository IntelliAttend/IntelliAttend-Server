import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())

from google.cloud.firestore import FieldFilter

from app.core.firebase import db


async def cleanup_test_faculty():
    faculty_id = "FAC_TEST_99"
    print(f"🧹 CLEANING UP DATABASE FOR: {faculty_id}")
    print("=" * 40)

    try:
        # Delete from 'users' collection
        user_ref = db.collection("users").document(faculty_id)
        await user_ref.delete()
        print("✅ Deleted from 'users' collection.")

        # Delete from 'faculty' collection
        faculty_ref = db.collection("faculties").document(faculty_id)
        await faculty_ref.delete()
        print("✅ Deleted from 'faculty' collection.")

        # Delete from 'faculty_attendance' if any
        attendance_query = (
            db.collection("faculty_attendance")
            .where(filter=FieldFilter("faculty_id", "==", faculty_id))
            .stream()
        )
        async for doc in attendance_query:
            await doc.reference.delete()
        print("✅ Deleted any existing attendance records.")

        print("\n✨ Database is now clean for a fresh registration.")

    except Exception as e:
        print(f"❌ Error during cleanup: {e}")


if __name__ == "__main__":
    asyncio.run(cleanup_test_faculty())
