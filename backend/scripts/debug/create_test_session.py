#!/usr/bin/env python3
"""
Quick script to create a test session for QR code testing
Run this to get a valid session ID that exists in the database
"""
import sys
sys.path.append('/Users/balaseetharamanjaneyulu/Dev/IntelliAttend/backend')

from app.db.database import SessionLocal
from app.services.session_service import SessionService
from app.models.faculty import Faculty
from app.models.class_model import Class
from datetime import datetime

def create_test_session():
    db = SessionLocal()
    try:
        # Get or create test faculty
        faculty = db.query(Faculty).first()
        if not faculty:
            print("❌ No faculty found in database. Please seed data first.")
            return None
            
        # Get or create test class
        class_obj = db.query(Class).first()
        if not class_obj:
            print("❌ No class found in database. Please seed data first.")
            return None
        
        # Create session
        session = SessionService.create_session(
            db=db,
            faculty_id=faculty.id,
            class_id=class_obj.id
        )
        
        print("\n" + "="*60)
        print("✅ TEST SESSION CREATED SUCCESSFULLY")
        print("="*60)
        print(f"Session ID: {session.session_id}")
        print(f"OTP: {session.otp}")
        print(f"Expires at: {session.otp_expires_at}")
        print(f"Faculty: {faculty.name}")
        print(f"Class: {class_obj.class_code}")
        print("="*60)
        print("\n📋 INSTRUCTIONS:")
        print(f"1. Open: http://localhost:8080/index.html")
        print(f"2. Enter OTP: {session.otp}")
        print(f"3. Click Verify")
        print(f"4. Click START SESSION")
        print("="*60 + "\n")
        
        return session.session_id
        
    except Exception as e:
        print(f"❌ Error creating session: {e}")
        import traceback
        traceback.print_exc()
        return None
    finally:
        db.close()

if __name__ == "__main__":
    session_id = create_test_session()
    if session_id:
        # Write session ID to a file for easy access
        with open('/tmp/test_session_id.txt', 'w') as f:
            f.write(session_id)
        print(f"✅ Session ID saved to: /tmp/test_session_id.txt")
