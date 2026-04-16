import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db


async def get_slot():
    doc_ref = db.collection("timetable_slots").document("slot_test_99_sunday")
    doc = await doc_ref.get()
    if doc.exists:
        print(f"✅ Slot Data: {doc.to_dict()}")
    else:
        print("❌ Slot not found.")


if __name__ == "__main__":
    asyncio.run(get_slot())
