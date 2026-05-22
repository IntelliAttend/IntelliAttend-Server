import asyncio
import os
import sys
from pathlib import Path
import firebase_admin
from firebase_admin import auth, firestore

# Setup path for imports
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

def initialize_firebase():
    if firebase_admin._apps:
        return
    cred_path = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS")
    if not cred_path:
        candidates = [
            PROJECT_ROOT / "backend" / "config" / "serviceAccountKey.json",
            PROJECT_ROOT / "config" / "serviceAccountKey.json",
        ]
        for p in candidates:
            if p.exists():
                cred_path = str(p)
                break
    if not cred_path:
        print("Error: serviceAccountKey.json not found.")
        sys.exit(1)
    cred = firebase_admin.credentials.Certificate(cred_path)
    firebase_admin.initialize_app(cred)

async def reset_smartboard(board_id: str, fingerprint: str, classroom_id: str, room_name: str, admin_email: str):
    db = firestore.AsyncClient()
    
    print(f"--- Starting Reset for {board_id} ---")
    
    # 1. Delete existing Firestore documents
    print(f"🗑️ Deleting Alias Doc: {board_id}")
    await db.collection('smart_boards').document(board_id).delete()
    
    print(f"🗑️ Deleting Fingerprint Doc: {fingerprint}")
    await db.collection('smart_boards').document(fingerprint).delete()
    
    # 2. Delete existing Firebase User (using board_id as UID or searching by email)
    email = f"{board_id.lower()}@smartboard.intelliattend.com"
    try:
        # Try deleting by board_id first (if used as UID)
        auth.delete_user(board_id)
        print(f"✅ Deleted legacy Firebase user with UID: {board_id}")
    except Exception:
        try:
            # Fallback: find by email and delete
            user = auth.get_user_by_email(email)
            auth.delete_user(user.uid)
            print(f"✅ Deleted legacy Firebase user by email: {email}")
        except Exception as e:
            print(f"ℹ️ No existing Firebase user found to delete: {e}")

    # 3. Generate NEW automated Firebase UID
    print(f"✨ Generating new automated Firebase UID...")
    temp_password = "ProvisionedPassword123!" # Board will change this or use OTP flow
    
    try:
        new_user = auth.create_user(
            email=email,
            password=temp_password,
            display_name=f"SmartBoard {board_id}"
        )
        # Set custom claims
        auth.set_custom_user_claims(new_user.uid, {"role": "smartboard"})
        print(f"✅ New Firebase User created!")
        print(f"   - UID: {new_user.uid}")
        print(f"   - Email: {email}")
    except Exception as e:
        print(f"❌ Failed to create new Firebase user: {e}")
        return

    # 4. Re-initialize Firestore with PENDING_DEVICE status
    print(f"📝 Initializing new Firestore record for {board_id}...")
    
    board_data = {
        "board_id": board_id,
        "firebase_uid": new_user.uid,
        "classroom_id": classroom_id,
        "room_name": room_name,
        "it_admin_email": admin_email,
        "status": "PENDING_DEVICE",
        "is_registered": False,
        "hardware_id": None,
        "fingerprint": None,
        "provisioned_at": firestore.SERVER_TIMESTAMP,
        "updated_at": firestore.SERVER_TIMESTAMP,
        "last_seen_at": None,
    }
    
    await db.collection('smart_boards').document(board_id).set(board_data)
    
    print(f"\n🚀 Reset & Re-provisioning Complete!")
    print(f"The SmartBoard {board_id} is now in 'PENDING_DEVICE' state.")
    print(f"Registration page will ignite upon next login on the physical device.")

if __name__ == "__main__":
    # Parameters for IASB-4208
    BOARD_ID = "IASB-4208"
    FINGERPRINT = "6c56692d1d58342df640c49e8310ac1f80e43231ab6b0b58bddfb770812114b1"
    CLASSROOM_ID = "room_4208"
    ROOM_NAME = "Hall 4208"
    ADMIN_EMAIL = "b.b.s.r.anji@gmail.com" # Fallback from previous logs
    
    initialize_firebase()
    asyncio.run(reset_smartboard(BOARD_ID, FINGERPRINT, CLASSROOM_ID, ROOM_NAME, ADMIN_EMAIL))
