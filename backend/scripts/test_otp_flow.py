import asyncio
import os
import sys

import httpx

# Configure path to allow imports
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.firebase import db
from app.repositories.user_repository import StudentRepository, UserRepository

API_BASE_URL = "http://127.0.0.1:8000/api/v1/auth"
TEST_USER_ID = "TESTUSR999"
TEST_USER_EMAIL = "testusr999@mrcet.ac.in"


async def main():
    print("--- Starting OTP Recovery Flow Test ---")

    # 1. Setup Test User
    print("1. Creating test user in Firestore...")
    user_repo = UserRepository()
    student_repo = StudentRepository()

    await user_repo.create_user(
        {
            "id": TEST_USER_ID,
            "email": TEST_USER_EMAIL,
            "role": "student",
            "roll_number": TEST_USER_ID,
            "password_hash": "old_password_hash",
        },
        user_id=TEST_USER_ID,
    )

    await student_repo.create(
        {
            "roll_number": TEST_USER_ID,
            "email": TEST_USER_EMAIL,
            "name": "Test User",
            "id": TEST_USER_ID,
        },
        doc_id=TEST_USER_ID,
    )
    print("   Test user created.")

    async with httpx.AsyncClient() as client:
        # 2. Trigger Forgot Password
        print("2. Calling /forgot-password endpoint...")
        resp = await client.post(
            f"{API_BASE_URL}/forgot-password", json={"id": TEST_USER_ID, "email": TEST_USER_EMAIL}
        )
        print("   Response:", resp.json())
        assert resp.json().get("success") == "True"

        # 3. Read OTP from DB
        print("3. Querying Firestore for OTP manually...")
        otp_doc = (
            await db.collection("otps").document(f"{TEST_USER_ID}_password_reset".lower()).get()
        )
        assert otp_doc.exists
        otp_pin = otp_doc.to_dict().get("otp")
        print(f"   Found OTP for {TEST_USER_ID}: {otp_pin}")

        # 4. Verify OTP
        print("4. Calling /verify-otp endpoint...")
        resp = await client.post(
            f"{API_BASE_URL}/verify-otp", json={"username": TEST_USER_ID, "otp": otp_pin}
        )
        print("   Response:", resp.json())
        assert resp.json().get("success") == "True"
        reset_token = resp.json().get("reset_token")

        # 5. Reset Password
        print("5. Calling /reset-password endpoint...")
        resp = await client.post(
            f"{API_BASE_URL}/reset-password",
            json={"token": reset_token, "new_password": "NewSecretPassword123!"},
        )
        print("   Response:", resp.json())
        assert resp.json().get("success") == "True"

    # 6. Verify password hash updated
    print("6. Verifying database updates...")
    updated_user = await user_repo.get_by_id(TEST_USER_ID)
    assert updated_user.get("password_hash") != "old_password_hash"
    print("   Password successfully updated!")

    # 7. Check Audit Logs!
    print("7. Checking Audit Logs in Firestore for the sequence...")
    # Fetch recent logs and filter locally to avoid firestore composite index issues
    logs_ref = db.collection("audit_logs").order_by("timestamp", direction="DESCENDING").limit(20)
    logs = [doc.to_dict() async for doc in logs_ref.stream()]

    user_logs = [log for log in logs if log.get("actor_id") == TEST_USER_ID]
    actions = [log.get("action_type") for log in user_logs]
    print("   Found logs for user:", actions)
    assert "PASSWORD_RESET_COMPLETED" in actions
    assert "OTP_VERIFICATION_SUCCESS" in actions
    assert "PASSWORD_RESET_OTP_REQUESTED" in actions

    # Clean up test user
    print("8. Cleaning up test data...")
    user_ref = db.collection(user_repo.collection_name).document(TEST_USER_ID)
    await user_ref.delete()
    student_ref = db.collection(student_repo.collection_name).document(TEST_USER_ID)
    await student_ref.delete()
    print("--- Test Completed Successfully! ---")


if __name__ == "__main__":
    asyncio.run(main())
