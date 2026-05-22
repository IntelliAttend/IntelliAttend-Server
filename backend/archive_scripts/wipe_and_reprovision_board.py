import asyncio
import os
import sys
import secrets
import string
from pathlib import Path
import firebase_admin
from firebase_admin import auth
from google.cloud import firestore as google_firestore
from google.oauth2 import service_account

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

def get_firebase_config():
    candidates = [
        os.environ.get("GOOGLE_APPLICATION_CREDENTIALS", ""),
        str(PROJECT_ROOT / "config" / "serviceAccountKey.json"),
        str(PROJECT_ROOT / "backend" / "config" / "serviceAccountKey.json"),
        "serviceAccountKey.json",
        "backend/config/serviceAccountKey.json",
        "config/serviceAccountKey.json",
    ]
    cred_path = next((p for p in candidates if p and os.path.exists(p)), None)
    if not cred_path:
        print("Error: serviceAccountKey.json not found.")
        sys.exit(1)
    return cred_path

def initialize_firebase(cred_path):
    if not firebase_admin._apps:
        cred = firebase_admin.credentials.Certificate(cred_path)
        firebase_admin.initialize_app(cred)

async def wipe_and_reprovision():
    cred_path = get_firebase_config()
    initialize_firebase(cred_path)
    credentials = service_account.Credentials.from_service_account_file(cred_path)
    db = google_firestore.AsyncClient(credentials=credentials, project=credentials.project_id)

    BOARD_ID = "IASB-4208"
    CLASSROOM_ID = "room_4208"
    ROOM_NAME = "Hall 4208"
    ADMIN_EMAIL = "23n31a6645@mrcet.ac.in"
    EMAIL = f"{BOARD_ID.lower()}@smartboard.intelliattend.com"

    print(f"🚀 Wiping and Re-provisioning SmartBoard: {BOARD_ID}")
    print()

    # --- STEP 1: WIPE OLD DATA ---
    print("🗑️  Step 1: Wiping old data...")

    await db.collection('smart_boards').document(BOARD_ID).delete()
    print(f"   ✅ Deleted Firestore doc: {BOARD_ID}")

    hw_query = db.collection('smart_boards').where("board_id", "==", BOARD_ID)
    hw_docs = [d async for d in hw_query.stream()]
    for d in hw_docs:
        print(f"   ✅ Deleted hardware binding: {d.id}")
        await db.collection('smart_boards').document(d.id).delete()

    try:
        u = auth.get_user_by_email(EMAIL)
        auth.delete_user(u.uid)
        print(f"   ✅ Deleted old Firebase Auth user: {EMAIL}")
    except auth.UserNotFoundError:
        print(f"   ℹ️  No existing Firebase Auth user for {EMAIL}")
    except Exception as e:
        print(f"   ℹ️  Could not delete Firebase user: {e}")

    # --- STEP 2: GENERATE NEW CREDENTIALS ---
    print()
    print("🔑 Step 2: Generating new credentials...")

    alphabet = string.ascii_letters + string.digits + "!@#$%^&*"
    password = ''.join(secrets.choice(alphabet) for _ in range(16))

    new_user = auth.create_user(
        email=EMAIL,
        password=password,
        display_name=f"SmartBoard {BOARD_ID}"
    )
    auth.set_custom_user_claims(new_user.uid, {"role": "smartboard"})
    print(f"   ✅ Firebase Auth user created with auto-generated UID")

    custom_token = auth.create_custom_token(new_user.uid)
    if isinstance(custom_token, bytes):
        custom_token = custom_token.decode('utf-8')

    from app.core.security import get_password_hash
    setup_password_hash = get_password_hash(password)

    # --- STEP 3: INITIALIZE FIRESTORE ---
    print()
    print("📝 Step 3: Initializing Firestore record...")

    board_data = {
        "board_id": BOARD_ID,
        "firebase_uid": new_user.uid,
        "status": "PENDING_DEVICE",
        "is_registered": False,
        "classroom_id": CLASSROOM_ID,
        "room_name": ROOM_NAME,
        "it_admin_email": ADMIN_EMAIL,
        "setup_password_hash": setup_password_hash,
        "provisioned_at": google_firestore.SERVER_TIMESTAMP,
        "hardware_id": None,
        "fingerprint": None,
        "capacity": 60,
    }

    await db.collection('smart_boards').document(BOARD_ID).set(board_data)
    print(f"   ✅ Firestore record created for {BOARD_ID}")

    # --- OUTPUT ---
    print()
    print("=" * 60)
    print("  SMARTBOARD PROVISIONING COMPLETE")
    print("=" * 60)
    print()
    print("  Identity & Authentication Models")
    print("  " + "-" * 56)
    print(f"  {'Identity Component':<30} {'Implementation':<30}")
    print(f"  {'─'*28:<30} {'─'*28:<30}")
    print(f"  {'SmartBoard ID':<30} {BOARD_ID:<30}")
    print(f"  {'Firebase UID':<30} {new_user.uid:<30}")
    print(f"  {'Initial Password':<30} {'<see below>':<30}")
    print(f"  {'Custom Token':<30} {'<see below>':<30}")
    print()
    print("  Provisioning: IASB-4208")
    print("  " + "-" * 56)
    print(f"  Board ID:         {BOARD_ID}")
    print(f"  Firebase UID:     {new_user.uid} (Auto-generated)")
    print(f"  Account Email:    {EMAIL}")
    print(f"  Setup Password:   {password}")
    print(f"  Classroom Bound:  {ROOM_NAME} (Room ID: {CLASSROOM_ID})")
    print(f"  Admin OTP Email:  {ADMIN_EMAIL}")
    print(f"  Status:           PENDING_DEVICE (awaiting physical ignition)")
    print()
    print(f"  Custom Token:")
    print(f"  {custom_token}")
    print()
    print("=" * 60)
    print()
    print("  Next Steps:")
    print(f"  1. On the physical SmartBoard, log in with:")
    print(f"     - Board ID:  {BOARD_ID}")
    print(f"     - Password:  {password}")
    print(f"  2. OTP will be sent to {ADMIN_EMAIL}")
    print(f"  3. Enter OTP on the board to complete hardware binding")
    print(f"  4. Board status changes to ACTIVE")
    print()

if __name__ == "__main__":
    asyncio.run(wipe_and_reprovision())
