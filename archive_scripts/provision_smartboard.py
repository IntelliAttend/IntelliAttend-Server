import json
import sys
import os
import argparse
from pathlib import Path
import firebase_admin
from firebase_admin import auth, credentials, firestore

PROJECT_ROOT = Path(__file__).resolve().parent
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
        print("Error: GOOGLE_APPLICATION_CREDENTIALS not set and no serviceAccountKey.json found.")
        sys.exit(1)

    cred = credentials.Certificate(cred_path)
    firebase_admin.initialize_app(cred)

def provision_board(board_id: str, classroom_id: str, password: str, it_admin_email: str, hardware_details: dict | None = None):
    db = firestore.client()
    email = f"{board_id.lower()}@smartboard.intelliattend.com"

    # 1. Create Firebase User — NO uid specified, let Firebase auto-generate
    try:
        user = auth.create_user(
            email=email,
            password=password,
            display_name=f"SmartBoard {board_id}"
        )
        auth.set_custom_user_claims(user.uid, {"role": "smartboard"})
        firebase_uid = user.uid
        print(f"✅ Firebase User created (UID: {firebase_uid})")
    except auth.EmailAlreadyExistsError:
        existing = auth.get_user_by_email(email)
        firebase_uid = existing.uid
        auth.update_user(firebase_uid, password=password)
        print(f"⚠️ Firebase User already exists (UID: {firebase_uid}). Password updated.")
    except Exception as e:
        print(f"❌ Error creating Firebase user: {e}")
        return

    # 2. Generate Firebase Custom Token for the board
    try:
        custom_token = auth.create_custom_token(firebase_uid, {"role": "smartboard"})
        custom_token_str = custom_token.decode("utf-8") if isinstance(custom_token, bytes) else str(custom_token)
        print(f"✅ Custom Token generated")
    except Exception as e:
        print(f"❌ Error generating custom token: {e}")
        custom_token_str = None
        return

    # 3. Create/Update Firestore Record
    board_ref = db.collection("smart_boards").document(board_id)

    classroom_doc = db.collection("classrooms").document(classroom_id).get()
    room_data = classroom_doc.to_dict() if classroom_doc.exists else {}

    board_data = {
        "board_id": board_id,
        "firebase_uid": firebase_uid,
        "email": email,
        "classroom_id": classroom_id,
        "room_name": room_data.get("name") or room_data.get("room_number") or classroom_id,
        "building": room_data.get("building", "Unknown"),
        "department": room_data.get("department", "Unknown"),
        "it_admin_email": it_admin_email,
        "custom_token": custom_token_str,
        "status": "PROVISIONED",
        "is_registered": False,
        "hardware_id": None,
        "provisioned_at": firestore.SERVER_TIMESTAMP,
        "last_seen_at": None,
    }

    if hardware_details:
        board_data["hardware_details"] = hardware_details

    board_ref.set(board_data)
    print(f"✅ Firestore record initialized for {board_id} (Room: {classroom_id})")
    if hardware_details:
        print(f"  Hardware specs: {len(hardware_details)} fields stored")

    print(f"\n{'='*60}")
    print(f"  Provisioning Complete — IASB-4208")
    print(f"{'='*60}")
    print(f"  Board ID:         {board_id}")
    print(f"  Firebase UID:     {firebase_uid} (Auto-generated)")
    print(f"  Account Email:    {email}")
    print(f"  Setup Password:   {password}")
    print(f"  Custom Token:     {custom_token_str}")
    print(f"  Classroom Bound:  {room_data.get('name') or classroom_id} (Room ID: {classroom_id})")
    print(f"  Admin Email:      {it_admin_email}")
    print(f"{'='*60}")
    print(f"  Status: is_registered = False")

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Provision a new SmartBoard")
    parser.add_argument("--id", required=True, help="SmartBoard ID (e.g., IASB-101)")
    parser.add_argument("--room", required=True, help="Classroom ID (e.g., room_4208)")
    parser.add_argument("--password", required=True, help="Initial password for registration")
    parser.add_argument("--admin-email", required=True, help="IT Admin email for OTP verification")
    parser.add_argument("--hardware-json", help="JSON string of full hardware specs (brand, model, storage, RAM, CPU, screen, firmware, etc.)")

    args = parser.parse_args()

    hardware_details = None
    if args.hardware_json:
        try:
            hardware_details = json.loads(args.hardware_json)
        except json.JSONDecodeError as e:
            print(f"❌ Invalid --hardware-json: {e}")
            sys.exit(1)

    initialize_firebase()
    provision_board(args.id, args.room, args.password, args.admin_email, hardware_details)
