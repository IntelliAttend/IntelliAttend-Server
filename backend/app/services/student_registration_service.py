import logging
import random
import string
from datetime import datetime, timedelta

from fastapi import HTTPException

from app.core.firebase import db
from app.core.security import get_password_hash
from app.utils.email_utils import send_otp_email

logger = logging.getLogger(__name__)


class StudentRegistrationService:
    @staticmethod
    async def initiate_registration(roll_number: str) -> dict:
        """
        Step 1: Initiate registration.
        - Translates roll number to email.
        - Generates OTP.
        - Stores OTP in Firestore.
        """
        # Normalize roll number and create email
        normalized_roll = roll_number.strip().lower()
        email = f"{normalized_roll}@mrcet.ac.in"

        otp = "".join(random.choices(string.digits, k=6))
        expiry = datetime.utcnow() + timedelta(minutes=10)

        # Update student record in Firestore using normalized roll number
        student_ref = db.collection("students").document(normalized_roll)

        # Check if already registered
        student_doc = await student_ref.get()
        if student_doc.exists:
            data = student_doc.to_dict()
            if data.get("is_registered"):
                return {
                    "status": "already_registered",
                    "message": "This roll number is already registered. Please login.",
                    "roll_number": normalized_roll,
                }

        await student_ref.set(
            {
                "email": email,
                "registration_otp": otp,
                "otp_expiry": expiry,
                "is_registered": False,
                "updated_at": datetime.utcnow(),
            },
            merge=True,
        )

        # Send actual email
        email_sent = await send_otp_email(email, otp)

        return {
            "status": "success",
            "message": (
                f"OTP sent to {email}"
                if email_sent
                else f"OTP generated for {email} (Email failed to send)"
            ),
            "email_sent": email_sent,
            "debug_otp": otp,  # Keep for convenience during dev
        }

    @staticmethod
    async def verify_otp(roll_number: str, otp: str) -> bool:
        """
        Step 2: Verify OTP.
        """
        normalized_roll = roll_number.strip().lower()
        student_ref = db.collection("students").document(normalized_roll)
        student_doc = await student_ref.get()

        if not student_doc.exists:
            raise HTTPException(status_code=404, detail="Student not found")

        data = student_doc.to_dict()
        stored_otp = data.get("registration_otp")
        expiry = data.get("otp_expiry")

        if not stored_otp or stored_otp != otp:
            raise HTTPException(status_code=400, detail="Invalid OTP")

        if expiry and datetime.utcnow() > expiry.replace(tzinfo=None):
            raise HTTPException(status_code=400, detail="OTP expired")

        # Mark OTP as verified
        await student_ref.set({"otp_verified": True}, merge=True)
        return True

    @staticmethod
    async def complete_registration(
        roll_number: str, password: str, device_id: str, device_fingerprint: str
    ) -> bool:
        """
        Step 3: Complete registration.
        - Save password hash.
        - Bind device ID & SHA-256 Fingerprint.
        - Mark as registered.
        """
        normalized_roll = roll_number.strip().lower()
        logger.info("🏁 Starting registration completion for: %s", normalized_roll)
        logger.debug("Device ID: %s, Fingerprint: %s", device_id, device_fingerprint)

        try:
            student_ref = db.collection("students").document(normalized_roll)
            student_doc = await student_ref.get()

            if not student_doc.exists:
                # Fallback to uppercase
                upper_roll = roll_number.strip().upper()
                logger.debug("Lower doc not found, trying upper: %s", upper_roll)
                student_ref = db.collection("students").document(upper_roll)
                student_doc = await student_ref.get()
                if not student_doc.exists:
                    logger.error("❌ Student %s NOT FOUND in database", roll_number)
                    raise HTTPException(status_code=404, detail="Student not found")

            data = student_doc.to_dict()
            logger.debug(
                "Student document found. Current data: %s",
                {k: v for k, v in data.items() if "otp" not in k},
            )

            if not data.get("otp_verified"):
                logger.error("❌ OTP NOT VERIFIED for student %s", normalized_roll)
                raise HTTPException(status_code=400, detail="OTP not verified")

            logger.info("⚙️ Hashing password...")
            password_hash = get_password_hash(password)

            update_payload = {
                "password_hash": password_hash,
                "device_id": device_id,
                "device_fingerprint": device_fingerprint,
                "is_registered": True,
                "otp_verified": False,
                "registration_otp": None,
                "account_status": "ACTIVE",
                "updated_at": datetime.utcnow(),
            }

            logger.info("💾 Writing to 'students' collection...")
            await student_ref.set(update_payload, merge=True)

            logger.info("💾 Writing to 'users' collection for unified auth...")
            user_ref = db.collection("users").document(normalized_roll)
            await user_ref.set(
                {
                    "email": data.get("email"),
                    "role": "student",
                    "password_hash": password_hash,
                    "name": data.get("name", normalized_roll),
                    "id": normalized_roll,
                    "roll_number": normalized_roll,
                },
                merge=True,
            )

            logger.info("✅ Registration SUCCESSFUL for student %s", normalized_roll)
            return True

        except Exception as e:
            logger.exception(
                "🔥 CRITICAL FAILURE in complete_registration for %s: %s", normalized_roll, str(e)
            )
            raise
