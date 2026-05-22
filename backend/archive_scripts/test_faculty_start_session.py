#!/usr/bin/env python3
"""Test POST /api/v1/faculty/start_session endpoint via HTTP."""

import asyncio, sys, os, json

sys.path.insert(0, os.path.dirname(__file__))
os.environ.setdefault("FIREBASE_API_KEY", "AIzaSyDU8AExON7wYBI1CgE-6wWFCPOHbjDS-Nc")

import httpx
from firebase_admin import auth as firebase_auth
import firebase_admin
from app.core.firebase import initialize_firebase

initialize_firebase()


async def get_id_token(uid: str, email: str) -> str:
    custom = firebase_auth.create_custom_token(uid, {"email": email})
    async with httpx.AsyncClient() as cli:
        r = await cli.post(
            "https://identitytoolkit.googleapis.com/v1/accounts:signInWithCustomToken"
            f"?key={os.environ['FIREBASE_API_KEY']}",
            json={"token": custom.decode("utf-8"), "returnSecureToken": True},
            timeout=10,
        )
        data = r.json()
        if "idToken" not in data:
            raise RuntimeError(f"Sign-in failed: {data}")
        return data["idToken"]


async def test():
    uid = "NWSIyS4tIKRmAC3NWm8UecjnJaY2"
    email = "fac03@mrcet.ac.in"
    slot_id = "SLOT_CSE-AIML-A_2025_Friday_P1"

    print(f"🔑 Getting Firebase ID token for {email} (UID={uid})...")
    token = await get_id_token(uid, email)
    print(f"   Token: {token[:40]}...")

    print(f"\n🚀 POST /api/v1/faculty/start_session  slot_id={slot_id}")
    async with httpx.AsyncClient() as cli:
        resp = await cli.post(
            "http://localhost:8000/api/v1/faculty/start_session",
            json={"slot_id": slot_id},
            headers={"Authorization": f"Bearer {token}"},
            timeout=15,
        )
        print(f"   HTTP {resp.status_code}")
        try:
            print(f"   Response: {json.dumps(resp.json(), indent=2)}")
        except Exception:
            print(f"   Response: {resp.text}")

    print("\n✅ Test complete")


if __name__ == "__main__":
    asyncio.run(test())
