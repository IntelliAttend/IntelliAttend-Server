import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())

from google.cloud.firestore import FieldFilter

from app.core.firebase import db


async def delete_classes():
    faculty_email = "fac99@mrcet.ac.in"
    faculty_id = "FAC99"

    print(f"🧹 Deleting AI and FSD classes for {faculty_email}...")

    # 1. Delete Timetable Slots
    slots_ref = db.collection("timetable_slots")

    # We know some IDs, but let's query to be safe
    deleted_slots = 0
    async for doc in slots_ref.where(
        filter=FieldFilter("faculty_emails", "array_contains", faculty_email)
    ).stream():
        data = doc.to_dict()
        subj = str(data.get("subject_id", "")).upper()
        # Check for AI or FSD (or the test ID we found earlier)
        if any(x in subj for x in ["AI", "FSD", "FULL STACK", "SUB_TEST_V4"]):
            print(f"🗑️ Deleting slot: {doc.id} ({subj})")
            await slots_ref.document(doc.id).delete()
            deleted_slots += 1

    # 2. Delete Live Sessions
    sessions_ref = db.collection("sessions")
    deleted_sessions = 0
    async for doc in sessions_ref.where(
        filter=FieldFilter("faculty_email", "==", faculty_email)
    ).stream():
        data = doc.to_dict()
        course_id = str(data.get("course_id", "")).upper()
        if any(x in course_id for x in ["AI", "FSD"]):
            print(f"🗑️ Deleting session: {doc.id} ({course_id})")
            await sessions_ref.document(doc.id).delete()
            deleted_sessions += 1

    # 3. Clean up Courses (Optional but good for data cleanliness)
    courses_ref = db.collection("subjects")
    deleted_courses = 0
    for cid in ["COURSE_AI_fac99", "COURSE_FSD_fac99"]:
        doc = await courses_ref.document(cid).get()
        if doc.exists:
            print(f"🗑️ Deleting course: {cid}")
            await courses_ref.document(cid).delete()
            deleted_courses += 1

    print("\n✅ Cleanup Complete:")
    print(f"   - Slots deleted: {deleted_slots}")
    print(f"   - Sessions deleted: {deleted_sessions}")
    print(f"   - Courses deleted: {deleted_courses}")


if __name__ == "__main__":
    asyncio.run(delete_classes())
