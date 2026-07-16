import asyncio
import uuid
import random
import string

import firebase_admin
from firebase_admin import auth as firebase_auth, credentials
from sqlalchemy import text

from app.core.database import get_session_factory
from app.models.user import User

cred = credentials.Certificate("serviceAccountKey.json")
firebase_admin.initialize_app(cred)

async def create_faculty():
    email = "Teja@mrcet.ac.in"
    name = "Teja"
    temp_password = "Temp@12345"  # temporary, will be overwritten during OTP registration
    
    # 1. Create Firebase Auth user
    try:
        fb_user = firebase_auth.get_user_by_email(email)
        print(f"Firebase user exists: {fb_user.uid}")
    except firebase_auth.UserNotFoundError:
        fb_user = firebase_auth.create_user(
            email=email,
            password=temp_password,
            display_name=name,
        )
        print(f"Created Firebase user: {fb_user.uid}")
    
    # 2. Create user in PostgreSQL
    user_id = uuid.uuid4().hex[:20]
    session_factory = get_session_factory()
    
    async with session_factory() as session:
        # Check if user already exists
        result = await session.execute(
            text("SELECT id FROM users WHERE email = :email"),
            {"email": email}
        )
        existing = result.fetchone()
        
        if existing:
            print(f"User already exists in DB: {existing[0]}")
            return
        
        await session.execute(
            text("""
                INSERT INTO users (id, email, role, name, firebase_uid, auth_status, first_login_completed, is_active, created_at, updated_at)
                VALUES (:id, :email, :role, :name, :firebase_uid, :auth_status, :first_login_completed, :is_active, NOW(), NOW())
            """),
            {
                "id": user_id,
                "email": email,
                "role": "faculty",
                "name": name,
                "firebase_uid": fb_user.uid,
                "auth_status": "pending",
                "first_login_completed": False,
                "is_active": True,
            }
        )
        await session.commit()
        print(f"Created user in DB: {user_id}")
        print(f"\nFaculty created successfully!")
        print(f"Email: {email}")
        print(f"Temporary Password: {temp_password}")
        print(f"\nThe faculty will need to:")
        print(f"1. Login with temp password")
        print(f"2. Go through OTP verification")
        print(f"3. Set permanent password")

asyncio.run(create_faculty())
