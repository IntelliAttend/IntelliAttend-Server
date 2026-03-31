import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import auth

def check_by_email():
    email = "fac03@mrcet.ac.in"
    print(f"📧 Searching Firebase Auth for: {email}")
    
    try:
        user = auth.get_user_by_email(email)
        print(f"✅ User Found!")
        print(f"🆔 Firebase UID: {user.uid}")
        print(f"👑 Custom Claims: {user.custom_claims}")
        
        if user.uid != "FAC03":
            print(f"⚠️ UID MISMATCH: User has UID '{user.uid}' instead of 'FAC03'.")
            
    except Exception as e:
        print(f"❌ Error: {e}")

if __name__ == "__main__":
    check_by_email()
