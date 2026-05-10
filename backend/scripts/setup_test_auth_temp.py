import asyncio
import os
import sys

sys.path.append(os.getcwd())

from app.core.firebase import auth, db

async def setup_test_users():
    test_users = [
        {"email": "fac03@mrcet.ac.in", "uid": "FAC03", "role": "faculty", "name": "DR GURUNADHAM"},
        {"email": "23n31a6645@mrcet.ac.in", "uid": "23N31A6645", "role": "student", "name": "Test Student"}
    ]
    
    password = "password123"
    print(f"🔧 SETUP AUTH FOR TEST USERS")
    
    for u in test_users:
        try:
            old_user = auth.get_user_by_email(u["email"])
            print(f"🗑️ Deleting old account: {u['email']}...")
            auth.delete_user(old_user.uid)
        except Exception:
            pass

        print(f"✨ Creating account: {u['email']}...")
        user = auth.create_user(
            uid=u["uid"],
            email=u["email"],
            password=password,
            display_name=u["name"],
        )
        
        auth.set_custom_user_claims(u["uid"], {"role": u["role"], "id": u["uid"]})
        
        # Keep them unregistered to test the full flow if needed, or register them
        await db.collection("users").document(u["uid"]).set(
            {
                "firebase_uid": u["uid"],
                "role": u["role"],
                "email": u["email"],
                "account_status": "ACTIVE",
                "is_registered": True, # Ensure login works immediately
            },
            merge=True,
        )
        print(f"✅ Created {u['email']} with password {password}")

if __name__ == "__main__":
    asyncio.run(setup_test_users())
