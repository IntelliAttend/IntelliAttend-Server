import asyncio
import os
import sys
from pathlib import Path
import firebase_admin
from firebase_admin import auth, firestore
from google.cloud import firestore as google_firestore
from google.oauth2 import service_account

def get_firebase_config():
    candidates = [
        "serviceAccountKey.json", 
        "backend/config/serviceAccountKey.json", 
        "config/serviceAccountKey.json", 
        "backend/serviceAccountKey.json",
        "../config/serviceAccountKey.json"
    ]
    cred_path = next((p for p in candidates if os.path.exists(p)), os.environ.get("GOOGLE_APPLICATION_CREDENTIALS"))
    if not cred_path:
        print("❌ ERROR: serviceAccountKey.json not found!")
        sys.exit(1)
    return cred_path

async def provision_board():
    cred_path = get_firebase_config()
    if not firebase_admin._apps:
        cred = firebase_admin.credentials.Certificate(cred_path)
        firebase_admin.initialize_app(cred)
    
    credentials = service_account.Credentials.from_service_account_file(cred_path)
    db = google_firestore.AsyncClient(credentials=credentials, project=credentials.project_id)

    # Use command line arg or default
    target_id = sys.argv[1] if len(sys.argv) > 1 else "IASB-4208"
    
    BOARD_ID = target_id.upper()
    PASSWORD = "Intelli#Board@2026"
    EMAIL = f"{BOARD_ID.lower()}@smartboard.intelliattend.com"
    
    print(f"\n🚀 Hard-Resetting SmartBoard: {BOARD_ID}")

    # 1. Clean up old records (Thorough Unlink)
    print("🗑️ Removing old database records and unlinking hardware...")
    
    # Delete the main alias record
    await db.collection('smart_boards').document(BOARD_ID).delete()
    
    # Find and delete any hardware bindings for this board
    hw_query = db.collection('smart_boards').where("board_id", "==", BOARD_ID)
    hw_docs = [d async for d in hw_query.stream()]
    for d in hw_docs:
        print(f"  - Unlinking hardware record: {d.id}")
        await db.collection('smart_boards').document(d.id).delete()
    
    try:
        u = auth.get_user_by_email(EMAIL)
        auth.delete_user(u.uid)
        print("✅ Deleted old Firebase user account.")
    except: pass

    # 2. Create New User (AUTO-GENERATED UID)
    print("✨ Creating Firebase User with AUTO-GENERATED UID...")
    user = auth.create_user(
        email=EMAIL,
        password=PASSWORD,
        display_name=f"SmartBoard {BOARD_ID}"
        # NOTE: No 'uid' parameter passed, so Firebase generates it automatically
    )
    auth.set_custom_user_claims(user.uid, {"role": "smartboard"})

    # 3. Generate Custom Token
    token_bytes = auth.create_custom_token(user.uid)
    token = token_bytes.decode('utf-8') if isinstance(token_bytes, bytes) else token_bytes

    # 4. Initialize Firestore (Mapped to the auto-generated UID)
    from app.core.security import get_password_hash
    setup_password_hash = get_password_hash(PASSWORD)

    # Derive room from Board ID (e.g. IASB-4102 -> room_4102)
    room_suffix = BOARD_ID.split('-')[-1] if '-' in BOARD_ID else BOARD_ID
    classroom_id = f"room_{room_suffix}"
    room_name = f"Hall {room_suffix}"

    board_data = {
        "board_id": BOARD_ID,
        "firebase_uid": user.uid,
        "status": "PENDING_DEVICE",
        "is_registered": False,
        "classroom_id": classroom_id,
        "room_name": room_name,
        "it_admin_email": "b.b.s.r.anji@gmail.com",
        "provisioned_at": google_firestore.SERVER_TIMESTAMP,
        "setup_password_hash": setup_password_hash,
        "hardware_id": None,
        "fingerprint": None,
        "capacity": 60
    }
    await db.collection('smart_boards').document(BOARD_ID).set(board_data)

    print("\n" + "="*60)
    print("🎊 PROVISIONING COMPLETE (Smartphone Style)")
    print("="*60)
    print(f"BOARD ID     : {BOARD_ID}")
    print(f"FIREBASE UID : {user.uid} (Auto-generated)")
    print(f"PASSWORD     : {PASSWORD}")
    print(f"CUSTOM TOKEN : {token}")
    print("="*60)

if __name__ == "__main__":
    asyncio.run(provision_board())
