import asyncio
import sys
import time
sys.path.insert(0, 'backend')

from app.core.firebase import db

async def get_otp_for_email(email: str):
    """Get the OTP for a specific email"""
    
    print(f"\nChecking OTP for: {email}")
    print("=" * 80)
    
    # Check the otps collection
    otp_doc = await db.collection("otps").document(email).get()
    
    if otp_doc.exists:
        otp_data = otp_doc.to_dict()
        print(f"OTP Document found:")
        for key, value in otp_data.items():
            print(f"  {key}: {value}")
        
        # Check if OTP is still valid
        import datetime
        created_at = otp_data.get("created_at")
        if created_at:
            # Handle Firestore timestamp
            if hasattr(created_at, 'seconds'):
                created_time = datetime.datetime.fromtimestamp(created_at.seconds)
            else:
                created_time = created_at
            
            now = datetime.datetime.now()
            if isinstance(created_time, datetime.datetime):
                diff = now - created_time
                print(f"\nOTP age: {diff.total_seconds():.0f} seconds")
                if diff.total_seconds() < 300:  # 5 minutes
                    print("Status: VALID (less than 5 minutes old)")
                else:
                    print("Status: EXPIRED (more than 5 minutes old)")
    else:
        print(f"No OTP found for {email}")
        print("Waiting for OTP generation...")
        
        # Keep checking for 60 seconds
        for i in range(12):  # Check every 5 seconds for 60 seconds
            await asyncio.sleep(5)
            otp_doc = await db.collection("otps").document(email).get()
            if otp_doc.exists:
                otp_data = otp_doc.to_dict()
                print(f"\nOTP Generated!")
                print(f"OTP Code: {otp_data.get('otp', 'N/A')}")
                print(f"Full data:")
                for key, value in otp_data.items():
                    print(f"  {key}: {value}")
                break
            else:
                print(f"  Still waiting... ({i+1}/12)")
        else:
            print("\nTimeout: No OTP generated in 60 seconds")
    
    print("=" * 80)

if __name__ == "__main__":
    email = "fac03@mrcet.ac.in"
    asyncio.run(get_otp_for_email(email))
