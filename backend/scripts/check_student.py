
import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db

async def check_student():
    print("🔍 Checking student document:")
    doc = await db.collection("students").document("23n31a6645@mrcet.ac.in").get()
    if doc.exists:
        print(f"📄 {doc.id}: {doc.to_dict()}")
    else:
        print("❌ Student not found.")

if __name__ == "__main__":
    asyncio.run(check_student())
