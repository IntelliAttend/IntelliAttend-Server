import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())

from google.cloud.firestore import FieldFilter
from app.core.firebase import db

async def search_db(pattern):
    print(f"🔍 Searching for '{pattern}' in all collections...")
    
    async for coll in db.collections():
        coll_name = coll.id
        # We can't easily search all fields without streaming everything
        # but we can try to find by ID or common fields
        doc_ref = coll.document(pattern)
        doc = await doc_ref.get()
        if doc.exists:
            print(f"✅ Found in {coll_name} as document ID!")
            print(f"   Data: {doc.to_dict()}")
            
        # Try searching by common fields
        for field in ["id", "subject_id", "course_id", "code"]:
            async for doc in coll.where(filter=FieldFilter(field, "==", pattern)).stream():
                print(f"✅ Found in {coll_name} field '{field}'!")
                print(f"   ID: {doc.id} | Data: {doc.to_dict()}")

if __name__ == "__main__":
    import sys
    pattern = sys.argv[1] if len(sys.argv) > 1 else "SUB_TEST_V4"
    asyncio.run(search_db(pattern))
