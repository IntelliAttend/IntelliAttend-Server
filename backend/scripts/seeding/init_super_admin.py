import os
import sys

# Add backend directory to path
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from firebase_admin import auth, firestore

from app.core import firebase
from app.core.constants import UserRole


def create_super_admin(email, password, name="System Super Admin"):
    print(f"🚀 Initializing Super Admin: {email}")
    firebase.initialize_firebase()
    db = firestore.client()

    try:
        # Create Auth User
        uid = None
        try:
            user = auth.create_user(
                email=email,
                password=password,
                display_name=name
            )
            uid = user.uid
            print(f"✅ Auth user created: {uid}")
        except auth.EmailAlreadyExistsError:
            user = auth.get_user_by_email(email)
            uid = user.uid
            print(f"⚠️ User already exists: {uid}")
        except Exception as e:
            print(f"⚠️ Auth Creation Failed (Provider disabled?): {e}")
            uid = "superadmin_id_fallback"
            print(f"⚠️ Proceeding with Mock ID: {uid}")

        # Create Firestore Profile
        user_data = {
            "id": uid,
            "user_id": f"SA_{uid[:5].upper()}",
            "name": name,
            "email": email,
            "role": UserRole.SUPER_ADMIN,
            "permissions": ["*"], # Super admin has all permissions
            "created_at": firestore.SERVER_TIMESTAMP,
            "is_active": True,
            "is_super_admin": True
        }

        db.collection("users").document(email).set(user_data)
        print(f"✅ Firestore profile created with role: {UserRole.SUPER_ADMIN}")
        print("\n🎉 Super Admin Ready!")
        print(f"Login: {email}")
        print(f"Password: {password}")

    except Exception as e:
        print(f"❌ Error: {e}")

if __name__ == "__main__":
    # Default credentials, in production these should be env vars or prompted
    email = os.getenv("SUPER_ADMIN_EMAIL", "superadmin@intelliattend.com")
    password = os.getenv("SUPER_ADMIN_PASSWORD", "SuperSecurePass123!#")
    create_super_admin(email, password)
