import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())



async def get_fac_otp():
    # Use command line arg if provided, otherwise default to FAC03
    fac_id = sys.argv[1].upper() if len(sys.argv) > 1 else "FAC03"
    print(f"🔍 Searching for OTP for faculty: {fac_id}")

    # 1. Check unified OTP collection (using standardized UPPERCASE key)
    otp_id = f"{fac_id}_registration"

    if otp_doc.exists:
        data = otp_doc.to_dict()
        return

    # 2. Check faculty document (alternative storage)
    if fac_doc.exists:
        data = fac_doc.to_dict()
        if otp:
            print(f"✅ FACULTY RECORD OTP: {otp}")
            return

    print(
        f"❌ No active registration OTP found for {fac_id}. Please ensure you clicked 'Register' in the app first."
    )


if __name__ == "__main__":
    asyncio.run(get_fac_otp())
