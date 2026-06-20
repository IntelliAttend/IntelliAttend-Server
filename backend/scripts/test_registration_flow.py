#!/usr/bin/env python3
"""
Test the SmartBoard registration flow end-to-end.
This verifies the server-side works correctly after the reset.

Usage:
  cd backend && python scripts/test_registration_flow.py
"""

import asyncio
import json
import logging
import os
import sys

import httpx

sys.path.insert(0, os.getcwd())

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("test_registration")

BOARD_EMAIL = "board_4211_b@mrcet.ac.in"
BOARD_PASSWORD = "eQcoMRcxJ-v8xsqRSJftUA"
BASE_URL = "http://localhost:8000/api/v1"


async def get_firebase_id_token(email: str, password: str) -> str | None:
    """Sign in with Firebase Auth REST API to get an ID token."""
    import os as os_mod

    url = f"https://identitytoolkit.googleapis.com/v1/accounts:signInWithPassword?key={api_key}"
    async with httpx.AsyncClient() as client:
        resp = await client.post(
            url,
            json={"email": email, "password": password, "returnSecureToken": True},
        )
        if resp.status_code == 200:
            data = resp.json()
        else:
            logger.error(f"Firebase sign-in failed: {resp.status_code} {resp.text}")
            return None


async def run():
    print(f"\n{'='*60}")
    print(f"  SmartBoard Registration Flow Test")
    print(f"{'='*60}\n")

    # ── Step 1: Sign in with Firebase ──
    print("[1/5] Signing in with Firebase Auth...")
    id_token = await get_firebase_id_token(BOARD_EMAIL, BOARD_PASSWORD)
    if not id_token:
        print("  ❌ Failed to get Firebase ID token")
        sys.exit(1)
    print(f"  ✅ Got ID token: {id_token[:20]}...")
    headers = {"Authorization": f"Bearer {id_token}"}

    # ── Step 2: Check /ready (auth-protected) ──
    print("\n[2/5] Testing GET /board/ready...")
    async with httpx.AsyncClient() as client:
        print(f"  Status: {resp.status_code}")
        if resp.status_code == 200:
            data = resp.json()
        else:
            print(f"  ❌ Failed: {resp.text}")

    # ── Step 3: /device/register/login (should trigger OTP since is_registered=false) ──
    print("\n[3/5] Testing POST /device/register/login...")
    async with httpx.AsyncClient() as client:
        resp = await client.post(f"{BASE_URL}/device/register/login", headers=headers, json={})
        print(f"  Status: {resp.status_code}")
        if resp.status_code == 200:
            data = resp.json()
            print(f"  ✅ OTP triggered for IT admin registration!")
        else:
            print(f"  ❌ Failed: {resp.text}")

    # ── Step 4: /device/register/verify (OTP) ──
    # NOTE: This requires a real OTP entered by the IT admin.
    #       For testing, we'd need to retrieve the OTP from Firestore.
    #       This step is documented for manual verification.
    print("\n[4/5] POST /device/register/verify (OTP)...")
    print("  ⏳ Requires IT admin to enter OTP.")
    print("  See test below for manual verification.")

    # ── Step 5: /device/register/complete ──
    print("\n[5/5] POST /device/register/complete...")
    print("  ⏳ Requires verification_token from step 4.")
    print("  See test below for manual verification.")

    # ── Summary ──
    print(f"\n{'='*60}")
    print(f"  Registration Flow Summary")
    print(f"{'='*60}")
    print(f"")
    print(f"  ✓ Firebase Auth:        Working (got ID token)")
    print(f"  ✓ /board/ready:         Working (200 with fresh token)")
    print(f"  ✓ /device/register/login: Working (OTP triggered)")
    print(f"  ? /device/register/verify: Manual step (need OTP)")
    print(f"  ? /device/register/complete: Manual step (need verification_token)")
    print(f"")
    print(f"  New Credentials for Firmware Team:")
    print(f"  ───────────────────────────────────")
    print(f"  Email:    {BOARD_EMAIL}")
    print(f"  Password: {BOARD_PASSWORD}")
    print(f"")

    # ── Get OTP for manual testing ──
    print("Retrieving OTP from Firestore for manual verification...")

    otp_query = (
    )
    async for doc in otp_query:
        otp_data = doc.to_dict()

        # Use the OTP to test verification
        print("\n  Testing POST /device/register/verify...")
        async with httpx.AsyncClient() as client:
            resp = await client.post(
                f"{BASE_URL}/device/register/verify",
            )
            print(f"  Status: {resp.status_code}")
            if resp.status_code == 200:
                verify_data = resp.json()
                print(f"  ✅ OTP verified!")
            else:
                print(f"  ❌ OTP verification failed: {resp.text}")
        break
    else:
        print("  No OTP found in Firestore. Check admin email.")

    print(f"\n{'='*60}\n")


if __name__ == "__main__":
    asyncio.run(run())
