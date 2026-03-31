import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db

async def inspect_fac99():
    print("🔍 Searching for faculty fac99@mrcet.ac.in...")
    
    # 1. Find user
    users_ref = db.collection("users")
    doc_ref = users_ref.document("fac99@mrcet.ac.in")
    doc = await doc_ref.get()
    
    faculty_id = "FAC99" # Default
    if doc.exists:
        data = doc.to_dict()
        print(f"✅ Found User Doc: {doc.id}")
        print(f"   Data: {data}")
        faculty_id = data.get("employee_id") or data.get("faculty_id") or faculty_id
    else:
        print("❌ No user found with ID fac99@mrcet.ac.in. Trying query...")
        query = users_ref.where("email", "==", "fac99@mrcet.ac.in").stream()
        async for doc in query:
            data = doc.to_dict()
            print(f"✅ Found User by Email: {doc.id}")
            print(f"   Data: {data}")
            faculty_id = data.get("employee_id") or data.get("faculty_id") or doc.id
            break

    print(f"🔬 Checking all timetable-related collections for '{faculty_id}' or 'fac99@mrcet.ac.in'...")
    
    collections = ["timetables", "timetable_slots", "schedules", "sessions"]
    
    for coll_name in collections:
        print(f"\n--- Collection: {coll_name} ---")
        coll_ref = db.collection(coll_name)
        
        # Try different possible field names for faculty
        possible_fields = ["faculty_id", "faculty_ids", "faculty_email", "teacher"]
        
        found_in_coll = False
        for field in possible_fields:
            if field == "faculty_ids":
                # For array fields
                q = coll_ref.where(field, "array_contains", faculty_id)
            else:
                q = coll_ref.where(field, "==", faculty_id)
            
            async for doc in q.stream():
                found_in_coll = True
                print(f"📅 [{field}] ID: {doc.id} | Data: {doc.to_dict()}")
            
            if field != "faculty_ids":
                q_email = coll_ref.where(field, "==", "fac99@mrcet.ac.in")
                async for doc in q_email.stream():
                    found_in_coll = True
                    print(f"📅 [{field} (email)] ID: {doc.id} | Data: {doc.to_dict()}")

        if not found_in_coll:
            print(f"   (No matches found in {coll_name})")

if __name__ == "__main__":
    asyncio.run(inspect_fac99())
