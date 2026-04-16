"""
Bootstrap script to create the initial Super Admin user.
Run this script from the backend directory.
"""

import asyncio
import os
import sys

# Add the current directory to sys.path to import app
sys.path.append(os.getcwd())

from google.cloud import firestore

from app.core.firebase import db
from app.core.security import get_password_hash


async def bootstrap_super_admin():
    print("--- IntelliAttend Super Admin Bootstrap ---")

    admin_id = input("Enter Super Admin ID (e.g., sysadmin): ")
    email = input("Enter Super Admin Email: ")
    name = input("Enter Super Admin Name: ")
    password = input("Enter Super Admin Password (min 8 chars): ")

    if len(password) < 8:
        print("Error: Password must be at least 8 characters.")
        return

    user_ref = db.collection("users").document(admin_id)
    doc = await user_ref.get()

    if doc.exists:
        confirm = input(f"User {admin_id} already exists. Overwrite? (y/n): ")
        if confirm.lower() != "y":
            print("Aborted.")
            return

    user_dict = {
        "id": admin_id,
        "email": email,
        "name": name,
        "role": "super_admin",
        "password_hash": get_password_hash(password),
        "created_at": firestore.SERVER_TIMESTAMP,
        "updated_at": firestore.SERVER_TIMESTAMP,
        "status": "ACTIVE",
    }

    await user_ref.set(user_dict)
    print(f"Successfully created Super Admin: {admin_id}")


if __name__ == "__main__":
    asyncio.run(bootstrap_super_admin())
