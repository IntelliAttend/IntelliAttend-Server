import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db

async def peek_otp():
    doc_id = "fac03_registration"
    print(f"🕵️ Peeking at OTP for: {doc_id}")
    
    doc = await db.collection("otps").document(doc_id).get()
    
    if doc.exists:
        data = doc.to_dict()
        otp = data.get("otp")
        expiry = data.get("expiry")
        print(f"✅ FOUND OTP: {otp}")
        print(f"⏰ Expiry: {expiry}")
    else:
        # Try checking for case-insensitive alternatives
        print(f"❌ Document {doc_id} not found. Searching collection...")
        all_otps = db.collection("otps").where("user_id", "==", "FAC03").stream()
        found = False
        async for o in all_otps:
            d = o.to_dict()
            print(f"🔍 Found Alternative: {d.get('otp')} (Purpose: {d.get('purpose')})")
            found = True
        
        if not found:
             print("❌ No OTP found for FAC03 in entire collection.")

if __name__ == "__main__":
    asyncio.run(peek_otp())
