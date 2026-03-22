import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db

async def get_email():
    fac_id = "fac03"
    print(f"🔍 Looking up email for: {fac_id}")
    
    doc = await db.collection("users").document(fac_id).get()
    if doc.exists:
        print(f"📧 REGISTERED EMAIL: {doc.to_dict().get('email')}")
    else:
        print("❌ Faculty ID not found in database.")

if __name__ == "__main__":
    asyncio.run(get_email())
