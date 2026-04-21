import asyncio
from app.core.firebase import db
from app.core.security import get_password_hash_async

from firebase_admin import auth as firebase_auth

async def find_or_create_admin():
    email = "admin@mrcet.ac.in"
    password = "admin123"
    
    # 1. Ensure Firestore User exists
    user_ref = db.collection("users").document(email)
    user_doc = await user_ref.get()
    
    hashed = await get_password_hash_async(password)
    admin_data = {
        "name": "System Admin",
        "email": email,
        "role": "super_admin",
        "password_hash": hashed,
        "status": "ACTIVE",
    }
    
    if not user_doc.exists:
        print(f"Creating Firestore record for {email}...")
        await user_ref.set(admin_data)
    else:
        print(f"Updating Firestore record for {email}...")
        await user_ref.update(admin_data)

    # 2. Ensure Firebase Auth User exists
    try:
        try:
            fb_user = firebase_auth.get_user_by_email(email)
            print(f"Firebase Auth user exists: {fb_user.uid}. Updating password...")
            firebase_auth.update_user(fb_user.uid, password=password)
        except firebase_auth.UserNotFoundError:
            print(f"Creating Firebase Auth user: {email}...")
            firebase_auth.create_user(email=email, password=password, display_name="System Admin")
            
        print("✅ Admin account synchronized with Firebase Authentication.")
    except Exception as e:
        print(f"⚠️ Firebase Auth sync error: {e}")

if __name__ == "__main__":
    asyncio.run(find_or_create_admin())
