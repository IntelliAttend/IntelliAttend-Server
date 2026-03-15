
import os
import sys

# Add backend directory to path
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from firebase_admin import auth, firestore

from app.core import firebase
from app.core.constants import UserRole


def create_infra_admin(email, password, name):
    firebase.initialize_firebase()
    db = firestore.client()

    try:
        # Create Auth User
        try:
            user = auth.create_user(
                email=email,
                password=password,
                display_name=name
            )
            print(f"✅ Auth user created: {user.uid}")
        except auth.EmailAlreadyExistsError:
            user = auth.get_user_by_email(email)
            print(f"⚠️ User already exists: {user.uid}")

        # Create Firestore Profile
        user_data = {
            "id": user.uid,
            "user_id": f"INFRA_{user.uid[:5].upper()}",
            "name": name,
            "email": email,
            "role": UserRole.INFRASTRUCTURE_ADMIN,
            "created_at": firestore.SERVER_TIMESTAMP,
            "is_active": True
        }

        db.collection("users").document(user.uid).set(user_data)
        print(f"✅ Firestore profile created with role: {UserRole.INFRASTRUCTURE_ADMIN}")
        print("\n🎉 Infrastructure Admin Ready!")
        print(f"Login: {email}")
        print(f"Password: {password}")

    except Exception as e:
        print(f"❌ Error: {e}")

if __name__ == "__main__":
    create_infra_admin("infra@mrcet.ac.in", "admin123", "Site Engineer")
