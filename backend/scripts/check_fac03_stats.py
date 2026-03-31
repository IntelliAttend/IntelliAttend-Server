import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db

async def check_stats():
    user_id = "FAC03"
    print(f"🔬 Checking 'faculty_stats' for: {user_id}")
    
    doc = await db.collection("faculty_stats").document(user_id).get()
    
    if doc.exists:
        print(f"✅ Found: {doc.to_dict()}")
    else:
        print(f"❌ NOT FOUND in 'faculty_stats'")

if __name__ == "__main__":
    asyncio.run(check_stats())
