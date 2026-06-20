"""
Check existing classrooms and create CSE-45 if missing
"""
import asyncio

async def main():
    print("📋 Existing classrooms:")
    print("-" * 50)
    
        data = doc.to_dict()

    print("-" * 50)
    
    # Check if CSE-45 exists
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
        
        print(f"✅ Classroom 'CSE-45' created successfully.")

if __name__ == "__main__":
    asyncio.run(main())
