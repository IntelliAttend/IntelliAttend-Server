import asyncio
import os
import sys
import secrets
import string
from pathlib import Path
import firebase_admin
from firebase_admin import auth, firestore

# Setup path for imports
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

def initialize_firebase():
    if firebase_admin._apps:
        return
    # Try multiple common paths for the key
    candidates = [
        "serviceAccountKey.json",
        "backend/config/serviceAccountKey.json",
        "config/serviceAccountKey.json",
        "backend/serviceAccountKey.json"
    ]
    cred_path = None
    for p in candidates:
        if os.path.exists(p):
            cred_path = p
            break
            
    if not cred_path:
        # Check env var
        cred_path = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS")
        
    if not cred_path:
        raise FileNotFoundError("Firebase Service Account Key not found. Please ensure serviceAccountKey.json exists.")
        
    cred = firebase_admin.credentials.Certificate(cred_path)
    firebase_admin.initialize_app(cred)

async def generate_and_provision(board_id: str):
    initialize_firebase()
    db = firestore.AsyncClient()
    
    # 1. Generate a Secure Random Password
    alphabet = string.ascii_letters + string.digits + "!@#$%^&*"
    password = ''.join(secrets.choice(alphabet) for i in range(16))
    
    email = f"{board_id.lower()}@smartboard.intelliattend.com"
    
    print(f"--- Provisioning {board_id} ---")
    
    # 2. Manage Firebase User
    try:
        # Check if user exists
        try:
            user = auth.get_user_by_email(email)
            auth.delete_user(user.uid)
            print(f"🗑️ Cleaned up existing user: {email}")
        except Exception:
            pass

        # Create new user
        # Note: We let Firebase generate the UID for "automated" feel, or use board_id.
        # User requested "automated firebase UID code", so we'll let Firebase generate a random UID.
        new_user = auth.create_user(
            email=email,
            password=password,
            display_name=f"SmartBoard {board_id}"
        )
        
        # Set Role Claim
        auth.set_custom_user_claims(new_user.uid, {"role": "smartboard"})
        
        # 3. Generate Custom Token (This is the 'Auto-generated Token')
        # This token can be used by the board to sign in without typing a password if needed,
        # or as a proof of provisioned identity.
        custom_token = auth.create_custom_token(new_user.uid).decode('utf-8')
        
        # 4. Initialize Firestore
        board_data = {
            "board_id": board_id,
            "firebase_uid": new_user.uid,
            "status": "PENDING_DEVICE",
            "is_registered": False,
            "it_admin_email": "b.b.s.r.anji@gmail.com",
            "room_name": "Hall 4208",
            "classroom_id": "room_4208",
            "provisioned_at": firestore.SERVER_TIMESTAMP,
            "hardware_id": None,
            "fingerprint": None
        }
        
        await db.collection('smart_boards').document(board_id).set(board_data)
        
        print("\n" + "="*50)
        print("🚀 SMARTBOARD PROVISIONING SECURE DATA")
        print("="*50)
        print(f"SmartBoard ID : {board_id}")
        print(f"Firebase UID  : {new_user.uid}")
        print(f"Email Account : {email}")
        print(f"Password      : {password}")
        print(f"Custom Token  : {custom_token}")
        print("="*50)
        print("\nStatus: PENDING_DEVICE (Awaiting Physical Ignition)")
        
    except Exception as e:
        print(f"❌ Error during provisioning: {e}")

if __name__ == "__main__":
    try:
        asyncio.run(generate_and_provision("IASB-4208"))
    except FileNotFoundError as e:
        print(f"Error: {e}")
        print("\nFallback: Since I cannot access your private Firebase keys, please run this script locally.")
