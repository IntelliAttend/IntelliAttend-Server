import asyncio
import os
import sys
import json

# Add backend to path
sys.path.append(os.path.join(os.getcwd(), "backend"))

async def read_doc():
    try:
        from app.core.firebase import db
        doc_ref = db.collection("timetable_slots").document("slot_cse45_thursday_test")
        doc = await doc_ref.get()
        if doc.exists:
            data = doc.to_dict()
            print(json.dumps(data, indent=2, default=str))
        else:
            print("Document 'slot_cse45_thursday_test' not found in 'timetable_slots' collection.")
    except Exception as e:
        print(f"Error: {e}")

if __name__ == "__main__":
    asyncio.run(read_doc())
