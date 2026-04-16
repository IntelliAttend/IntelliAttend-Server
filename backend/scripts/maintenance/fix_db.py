import asyncio
import os
import sys

# Add backend to path
sys.path.append(os.getcwd())


async def fix_database():
    from app.core.firebase import db

    student_id_upper = "23N31A6645"
    student_id_lower = "23n31a6645"

    doc_upper = await db.collection("students").document(student_id_upper).get()
    doc_lower = await db.collection("students").document(student_id_lower).get()

    if doc_upper.exists:
        data = doc_upper.to_dict()
        # Merge into lowercase document
        await db.collection("students").document(student_id_lower).set(data, merge=True)
        print(f"Data merged from {student_id_upper} to {student_id_lower}")

        # Also ensure the name is correct in the 'users' collection
        user_doc = await db.collection("users").document(student_id_lower).get()
        if user_doc.exists:
            await db.collection("users").document(student_id_lower).update(
                {"name": data.get("name")}
            )
            print(f"User name updated in 'users' collection for {student_id_lower}")
    else:
        print(f"Uppercase document {student_id_upper} not found.")


if __name__ == "__main__":
    asyncio.run(fix_database())
