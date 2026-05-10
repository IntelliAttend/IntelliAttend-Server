import asyncio
import os
import sys

# Add backend to path
sys.path.append(os.getcwd())

async def check_students_full():
    from app.core.firebase import db
    ids = ["23N31A6645", "23n31a6645", "23n31a6645@mrcet.ac.in"]
    for id in ids:
        doc = await db.collection("students").document(id).get()
        print(f"Student ID: '{id}' | Exists: {doc.exists}")
        if doc.exists:
            print(f"  Data: {doc.to_dict()}")

if __name__ == "__main__":
    asyncio.run(check_students_full())
