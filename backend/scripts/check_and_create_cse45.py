"""
Check existing classrooms and create CSE-45 if missing
"""
import asyncio
from app.core.firebase import db

async def main():
    print("📋 Existing classrooms:")
    print("-" * 50)
    
    async for doc in db.collection("classrooms").stream():
        data = doc.to_dict()
        print(f"  ID: {doc.id} | Room: {data.get('room_number', 'N/A')} | Building: {data.get('building', 'N/A')}")

    print("-" * 50)
    
    # Check if CSE-45 exists
    cse45 = await db.collection("classrooms").document("CSE-45").get()
    if cse45.exists:
        print(f"\n✅ Classroom 'CSE-45' already exists: {cse45.to_dict()}")
    else:
        print(f"\n❌ Classroom 'CSE-45' NOT found.")
        print(f"\n🔧 Creating classroom 'CSE-45'...")
        
        classroom_data = {
            "room_number": "CSE-45",
            "room_name": "CSE Lab 45",
            "building": "CSE Block",
            "floor": 4,
            "capacity": 60,
            "room_type": "lab",
            "status": "active",
            "created_at": asyncio.get_event_loop().time(),
        }
        
        await db.collection("classrooms").document("CSE-45").set(classroom_data)
        print(f"✅ Classroom 'CSE-45' created successfully.")

if __name__ == "__main__":
    asyncio.run(main())
