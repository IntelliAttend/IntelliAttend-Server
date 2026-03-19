"""
OTP Service - Handles generation and verification of 6-digit PINs using Firestore.
"""

import logging
import secrets
import string
from datetime import datetime, timedelta, timezone
from typing import Any

from app.core.firebase import db

logger = logging.getLogger(__name__)
from app.core.firebase import db
from app.utils.email_utils import send_otp_email

logger = logging.getLogger(__name__)

class OTPService:
    COLLECTION_OTPS = "otps"

    @staticmethod
    async def generate_otp(user_id: str, email: str, purpose: str = "password_reset") -> str:
        """
        Generate a 6-digit numeric PIN and store it in Firestore.
        """
        # Generate 6-digit numeric PIN
        otp = "".join(secrets.choice(string.digits) for _ in range(6))

        # Set expiry (10 minutes)
        expiry = datetime.now(timezone.utc) + timedelta(minutes=10)

        otp_data = {
            "user_id": user_id,
            "email": email,
            "otp": otp,
            "purpose": purpose,
            "expiry": expiry,
            "used": False,
            "created_at": datetime.now(timezone.utc)
        }

        # Use a deterministic ID to ensure only one active OTP per user/purpose
        doc_id = f"{user_id}_{purpose}".lower()
        await db.collection(OTPService.COLLECTION_OTPS).document(doc_id).set(otp_data)

        # Map purpose to a friendly subject
        subject_map = {
            "password_reset": "IntelliAttend - Password Reset PIN",
            "registration": "IntelliAttend - Device Registration PIN",
            "mfa": "IntelliAttend - Security Login PIN"
        }
        subject = subject_map.get(purpose, "IntelliAttend - Security PIN")

        # Send Email (async background)
        import asyncio
        asyncio.create_task(send_otp_email(email, otp, subject))

        # Log for debugging (until Email Service is wired)
        logger.info(f"OTP_LOG: PIN [{otp}] generated for {user_id} ({email})")

        return otp


    @staticmethod
    async def verify_otp(user_id: str, otp: str, purpose: str = "password_reset") -> bool:
        """
        Verify the 6-digit PIN and mark it as used.
        """
        doc_id = f"{user_id}_{purpose}".lower()
        otp_ref = db.collection(OTPService.COLLECTION_OTPS).document(doc_id)
        doc = await otp_ref.get()
        
        if not doc.exists:
            return False
            
        data = doc.to_dict()
        
        if data.get("used") or data.get("otp") != otp:
            return False
            
        # Check expiry
        expiry = data.get("expiry")
        if expiry < datetime.now(timezone.utc):
            return False
            
        # Success: Mark as used
        await otp_ref.update({"used": True})
        return True
