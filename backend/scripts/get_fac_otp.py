import asyncio
import os
import sys
from datetime import datetime

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db

async def get_fac_otp():
    # Use command line arg if provided, otherwise default to FAC03
    fac_id = sys.argv[1].upper() if len(sys.argv) > 1 else "FAC03"
    print(f"🔍 Searching for OTP for faculty: {fac_id}")
    
    # 1. Check unified OTP collection (using standardized UPPERCASE key)
    otp_id = f"{fac_id}_registration"
    otp_doc = await db.collection("otps").document(otp_id).get()
    
    if otp_doc.exists:
        data = otp_doc.to_dict()
        print(f"✅ UNIFIED OTP: {data.get('otp')}")
        return

    # 2. Check faculty document (alternative storage)
    fac_doc = await db.collection("faculty").document(fac_id).get()
    if fac_doc.exists:
        data = fac_doc.to_dict()
        otp = data.get("registration_otp")
        if otp:
            print(f"✅ FACULTY RECORD OTP: {otp}")
            return
            
    print(f"❌ No active registration OTP found for {fac_id}. Please ensure you clicked 'Register' in the app first.")

if __name__ == "__main__":
    asyncio.run(get_fac_otp())
