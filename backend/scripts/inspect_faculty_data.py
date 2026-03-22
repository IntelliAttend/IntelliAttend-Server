import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db

async def inspect_faculty():
    print("🔍 Inspecting Faculty User Records...")
    
    # Query for users with role 'faculty'
    users_ref = db.collection("users")
    query = users_ref.where("role", "==", "faculty").limit(5)
    
    docs = query.stream()
    found = False
    
    async for doc in docs:
        found = True
        data = doc.to_dict()
        print(f"\n📄 Faculty User: {doc.id}")
        for key, value in data.items():
            if "password" not in key.lower(): # Skip passwords for privacy
                print(f"   - {key}: {value}")
                
    if not found:
        print("❌ No faculty users found in the database.")

if __name__ == "__main__":
    asyncio.run(inspect_faculty())
