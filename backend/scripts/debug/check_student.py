import asyncio
import os
import sys

# Add backend to path
sys.path.append(os.getcwd())


async def check_student():
    from app.core.firebase import db

    student_id = "23N31A6645"
    doc = await db.collection("students").document(student_id).get()
    if doc.exists:
        print("STUDENT_DATA_FOUND")
        print(doc.to_dict())
    else:
        print("STUDENT_DATA_NOT_FOUND")


if __name__ == "__main__":
    asyncio.run(check_student())
