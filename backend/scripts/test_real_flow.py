import asyncio
import os
import sys
import time

import httpx

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.firebase import db
from app.repositories.user_repository import StudentRepository, UserRepository
from app.utils.totp_validator import TOTPValidator

API_BASE_URL = "http://127.0.0.1:8000/api/v1"

FACULTY_ID = "FAC999"
FACULTY_PW = "faculty_pass"
STUDENT_ID = "STU999"
STUDENT_PW = "student_pass"


async def setup_test_users():
    user_repo = UserRepository()
    student_repo = StudentRepository()
    from app.core.security import get_password_hash

    # Faculty
    await user_repo.create_user(
        {
            "id": FACULTY_ID,
            "email": "fac999@mrcet.ac.in",
            "role": "faculty",
            "password_hash": get_password_hash(FACULTY_PW),
        },
        user_id=FACULTY_ID,
    )

    # Student
    await user_repo.create_user(
        {
            "id": STUDENT_ID,
            "email": "stu999@mrcet.ac.in",
            "role": "student",
            "roll_number": STUDENT_ID,
            "password_hash": get_password_hash(STUDENT_PW),
        },
        user_id=STUDENT_ID,
    )

    await student_repo.create(
        {
            "roll_number": STUDENT_ID,
            "email": "stu999@mrcet.ac.in",
            "name": "Test Real Flow Student",
            "id": STUDENT_ID,
            "is_registered": True,
            "registered_device_fingerprint": "abc-123-device-fingerprint",
        },
        doc_id=STUDENT_ID,
    )


async def main():
    print("--- Starting Full Attendance Flow Simulation ---")
    await setup_test_users()

    async with httpx.AsyncClient(timeout=30.0) as client:
        # 1. Login Faculty
        resp = await client.post(
            f"{API_BASE_URL}/auth/login",
            json={"username": FACULTY_ID, "password": FACULTY_PW, "role": "faculty"},
        )
        fac_token = resp.json()["access_token"]
        fac_headers = {"Authorization": f"Bearer {fac_token}"}

        # 2. Login Student
        resp = await client.post(
            f"{API_BASE_URL}/auth/login",
            json={"username": STUDENT_ID, "password": STUDENT_PW, "role": "student"},
        )
        stu_token = resp.json()["access_token"]
        stu_headers = {"Authorization": f"Bearer {stu_token}"}

        print("1. Faculty logged in, starting session...")
        # 3. Create Session
        resp = await client.post(
            f"{API_BASE_URL}/session/create",
            json={"faculty_id": FACULTY_ID, "course_id": "CS101", "device_id": "FAC_MOBILE_1"},
            headers=fac_headers,
        )
        session_data = resp.json()
        session_id = session_data["session_id"]
        otp = session_data["otp"]
        print(f"Session started! ID: {session_id}, OTP displayed on mobile: {otp}")

        print("2. SmartBoard verifying OTP...")
        # 4. Verify OTP (SmartBoard does this)
        resp = await client.post(
            f"{API_BASE_URL}/session/verify-otp",
            json={"otp": otp, "board_mac": "00:1B:44:11:3A:B7"},
        )
        assert (
            resp.json().get("status") == "success" or resp.json().get("success") == True
        ), f"SmartBoard OTP verification failed: {resp.json()}"
        print("SmartBoard verified OTP! Board linked.")

        # 5. Fetch session secretly to get the session_secret for QR generation
        session_doc = await db.collection("sessions").document(session_id).get()
        session_secret = session_doc.to_dict().get("session_secret")

        print("3. Generating Live QR Token (every 5 seconds on SmartBoard)...")
        # 6. Generate QR Token
        current_time_ms = int(time.time() * 1000)
        qr_token = TOTPValidator.generate_token(session_secret, current_time_ms)
        print(f"SmartBoard displays QR Token: {qr_token}")

        print("4. Student app scanning QR Token and submitting Trust Packet...")
        # 7. Submit Attendance
        payload = {
            "student_id": STUDENT_ID,
            "session_id": session_id,
            "qr_token": qr_token,
            "timestamp": current_time_ms,
            "device_fingerprint_hash": "abc-123-device-fingerprint",
            "gps_coords": {"lat": 17.5449, "lng": 78.4294, "acc": 5.0},
            "wifi_bssid": "00:1B:44:11:3A:B7",
            "ble_signal": {"uuid": "12345678-1234-1234-1234-123456789abc", "rssi": -45},
        }

        resp = await client.post(
            f"{API_BASE_URL}/attendance/submit", json=payload, headers=stu_headers
        )
        print("Response from Server:", resp.json())
        assert resp.status_code == 200, f"Attendance submission failed: {resp.text}"

        print("--- Simulation Complete! Real Flow Verified ---")


if __name__ == "__main__":
    asyncio.run(main())
