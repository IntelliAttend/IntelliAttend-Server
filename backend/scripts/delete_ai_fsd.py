import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())




async def delete_classes():
    faculty_email = "fac99@mrcet.ac.in"
    faculty_id = "FAC99"

    print(f"🧹 Deleting AI and FSD classes for {faculty_email}...")

    # 1. Delete Timetable Slots

    # We know some IDs, but let's query to be safe
    deleted_slots = 0
        data = doc.to_dict()
        # Check for AI or FSD (or the test ID we found earlier)
        if any(x in subj for x in ["AI", "FSD", "FULL STACK", "SUB_TEST_V4"]):
            print(f"🗑️ Deleting slot: {doc.id} ({subj})")
            deleted_slots += 1

    # 2. Delete Live Sessions
    deleted_sessions = 0
        data = doc.to_dict()
        if any(x in course_id for x in ["AI", "FSD"]):
            print(f"🗑️ Deleting session: {doc.id} ({course_id})")
            deleted_sessions += 1

    # 3. Clean up Courses (Optional but good for data cleanliness)
    deleted_courses = 0
    for cid in ["COURSE_AI_fac99", "COURSE_FSD_fac99"]:
        if doc.exists:
            print(f"🗑️ Deleting course: {cid}")
            deleted_courses += 1

    print("\n✅ Cleanup Complete:")
    print(f"   - Slots deleted: {deleted_slots}")
    print(f"   - Sessions deleted: {deleted_sessions}")
    print(f"   - Courses deleted: {deleted_courses}")


if __name__ == "__main__":
    asyncio.run(delete_classes())
