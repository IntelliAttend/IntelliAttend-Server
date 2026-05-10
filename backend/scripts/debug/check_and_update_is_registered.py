import asyncio
import os
import sys

# Add backend to path
sys.path.append(os.getcwd())

async def check_new_doc():
    from app.core.firebase import db
    doc = await db.collection("students").document("23n31a6645@mrcet.ac.in").get()
    if doc.exists:
        data = doc.to_dict()
        print(f"Data for 23n31a6645@mrcet.ac.in: {data}")
        if "is_registered" not in data:
            print("⚠️ 'is_registered' field MISSING! Adding it.")
            await db.collection("students").document("23n31a6645@mrcet.ac.in").update({"is_registered": True})
            print("✅ 'is_registered' set to True.")

if __name__ == "__main__":
    asyncio.run(check_new_doc())
