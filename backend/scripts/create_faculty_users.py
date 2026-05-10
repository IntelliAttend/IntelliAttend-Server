import asyncio
import os
import sys
from datetime import datetime

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db

# Default password hash for faculty (same as students for now)
DEFAULT_PASSWORD_HASH = (
    "$pbkdf2-sha256$29000$hPA.h9D6XwthDME4B2CMcQ$8uW3IWq7N3BsPxtXXl9wZbRniweTR2i5NghWK/2JCfQ"
)


def slugify(text):
    return text.lower().replace(" ", "").replace(".", "").replace("&", "and")


async def run():
    print("🚀 Creating User accounts for all Faculty members...")

    faculty_coll = db.collection("faculties")
    users_coll = db.collection("users")

    faculty_docs = faculty_coll.stream()
    created_count = 0
    existing_count = 0

    async for doc in faculty_docs:
        fac_data = doc.to_dict()
        fac_id = doc.id
        name = fac_data.get("name", "Unknown")

        # Construct consistent email and user ID
        user_id = f"{fac_id}_user"
        email_prefix = slugify(name)
        email = f"{email_prefix}@mrcet.ac.in"

        # Check if user already exists
        user_doc = await users_coll.document(user_id).get()

        if not user_doc.exists:
            await users_coll.document(user_id).set(
                {
                    "id": user_id,
                    "uid": user_id,
                    "email": email,
                    "role": "faculty",
                    "faculty_id": fac_id,  # Linking reference
                    "password_hash": DEFAULT_PASSWORD_HASH,
                    "created_at": datetime.now(),
                    "status": "active",
                }
            )
            print(f"✨ Created auth for: {name} ({email})")
            created_count += 1
        else:
            existing_count += 1

    print("\n📊 Faculty Auth Summary:")
    print(f"   Created: {created_count}")
    print(f"   Existing: {existing_count}")
    print(f"   Total Faculty Users: {created_count + existing_count}")


if __name__ == "__main__":
    asyncio.run(run())
