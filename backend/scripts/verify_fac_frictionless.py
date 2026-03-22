import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())

from app.services.registration_service import RegistrationService
from app.core.firebase import db

async def verify_logic():
    test_id = "FAC02"
    print(f"🚀 Verifying 'Zero-Friction' lookup for: {test_id}")
    
    try:
        # This should now lookup Mr. Md. Azhar's email automatically
        res = await RegistrationService.initiate_registration(test_id)
        print(f"   Status: {res['status']}")
        print(f"   Message: {res['message']}")
        
        # Verify in DB that 'users' doc was created with correct role/email
        user_doc = await db.collection("users").document(test_id.lower()).get()
        if user_doc.exists:
            data = user_doc.to_dict()
            print(f"   ✅ DB Sync Success!")
            print(f"   Resolved Email: {data.get('email')}")
            print(f"   Resolved Role: {data.get('role')}")
            
            if data.get('role') == 'faculty' and '@mrcet.ac.in' in data.get('email'):
                print("\n💯 SERVER-SIDE WIRE SUCCESSFUL!")
            else:
                print("\n❌ Error: Role or Email resolution mismatch.")
        else:
            print("❌ Error: User document not created.")

    except Exception as e:
        print(f"💥 Error: {str(e)}")

if __name__ == "__main__":
    asyncio.run(verify_logic())
