import asyncio
import os
import sys

import firebase_admin
from firebase_admin import auth as firebase_auth, credentials

cred = credentials.Certificate("serviceAccountKey.json")
firebase_admin.initialize_app(cred)


async def find_or_create_admin():
    # SECURITY: Never hardcode passwords. Read from environment variables.
    # Required: Set ADMIN_PASSWORD env var before running this script.
    email = os.environ.get("ADMIN_EMAIL", "admin@mrcet.ac.in")
    password = os.environ.get("ADMIN_PASSWORD")
    
    if not password:
        print("❌ SECURITY ERROR: ADMIN_PASSWORD environment variable is required.")
        print("   Run: ADMIN_PASSWORD='your-secure-password' python scripts/ensure_admin.py")
        sys.exit(1)
    
    if os.environ.get("ENVIRONMENT") != "development" and len(password) < 12:
        print("❌ SECURITY ERROR: ADMIN_PASSWORD must be at least 8 characters.")
        sys.exit(1)
    
    # 1. Ensure Firebase Auth User exists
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
