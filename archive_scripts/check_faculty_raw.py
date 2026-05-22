import asyncio
import sys
import json
sys.path.insert(0, 'backend')

from app.core.firebase import db

async def check_faculty_raw(email: str):
    """Check raw faculty document and search for device collections"""
    
    print(f"\nChecking faculty document structure: {email}")
    print("=" * 80)
    
    # Get raw faculty document
    faculty_doc = await db.collection("faculties").document(email).get()
    
    if faculty_doc.exists:
        data = faculty_doc.to_dict()
        print("Raw faculty document data:")
        print(json.dumps(data, indent=2, default=str))
    
    # List all collections in the database
    print("\n\nAll collections in the database:")
    collections = db.collections()
    async for collection in collections:
        print(f"  - {collection.id}")
    
    # Check for any collection that might contain device info
    possible_collections = ["user_devices", "faculty_devices", "device_registry", "registrations", "tokens"]
    
    print("\n\nChecking possible device collections:")
    for coll_name in possible_collections:
        try:
            docs = []
            async for doc in db.collection(coll_name).limit(5).stream():
                docs.append({"id": doc.id, **doc.to_dict()})
            if docs:
                print(f"\n  Collection '{coll_name}' exists with {len(docs)} doc(s):")
                for doc in docs[:2]:  # Show first 2
                    print(f"    {json.dumps(doc, indent=4, default=str)[:200]}...")
        except Exception as e:
            pass  # Collection doesn't exist
    
    print("\n" + "=" * 80)

if __name__ == "__main__":
    email = "fac03@mrcet.ac.in"
    asyncio.run(check_faculty_raw(email))
