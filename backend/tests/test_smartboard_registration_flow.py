"""
SmartBoard Registration Flow — End-to-End Simulation Test

Tests the full Phase 1 registration:
  1. Firebase sign-in → ID Token
  2. POST /api/v1/device/register/login → OTP triggered
  3. Read OTP from Redis
  4. POST /api/v1/device/register/verify → verification_token
  5. POST /api/v1/device/register/complete → hardware bound, custom_token returned
  6. Verify Firestore doc updated correctly
  7. Verify the board can now use protected endpoints

Requires: Redis running, Firebase ADC configured, server running on localhost:8000
"""

import asyncio
import json
import os
import sys
import time

import httpx

BOARD_ID = "IASB-4208"
BOARD_EMAIL = "iasb-4208@smartboard.intelliattend.com"
BOARD_PASSWORD = "1234567890"
FIREBASE_API_KEY = "AIzaSyBooFadQf3TZFvZOUJkihMUdgexrbeoQnE"
BASE_URL = "http://localhost:8000"

PASS = 0
FAIL = 0


def log_pass(msg):
    global PASS
    PASS += 1
    print(f"  ✅ {msg}")


def log_fail(msg, detail=""):
    global FAIL
    FAIL += 1
    print(f"  ❌ {msg}")
    if detail:
        for line in detail.splitlines():
            print(f"     {line}")


async def firebase_sign_in() -> str | None:
    """Sign in with Firebase REST API and return ID token."""
    url = f"https://identitytoolkit.googleapis.com/v1/accounts:signInWithPassword?key={FIREBASE_API_KEY}"
    payload = {"email": BOARD_EMAIL, "password": BOARD_PASSWORD, "returnSecureToken": True}
    async with httpx.AsyncClient() as c:
        resp = await c.post(url, json=payload)
    if resp.status_code != 200:
        log_fail("Firebase sign-in failed", resp.text)
        return None
    data = resp.json()
    log_pass(f"Firebase sign-in OK (localId={data.get('localId')[:12]}...)")
    return data["idToken"]


async def step1_initiate(id_token: str) -> dict | None:
    """POST /api/v1/device/register/login — initiate registration."""
    async with httpx.AsyncClient() as c:
        resp = await c.post(
            f"{BASE_URL}/api/v1/device/register/login",
            headers={"Authorization": f"Bearer {id_token}", "Content-Type": "application/json"},
            json={"smart_board_id": BOARD_ID, "password": BOARD_PASSWORD},
        )
    if resp.status_code != 200:
        log_fail("Step 1: Initiate registration", f"Status {resp.status_code}: {resp.text}")
        return None
    data = resp.json()
    if data.get("is_registered") is False and data.get("otp_required") is True:
        log_pass(f"Step 1: Initiate — is_registered=false, otp_required=true, classroom_id={data.get('classroom_id')}")
    else:
        log_fail(f"Step 1: Unexpected response shape", json.dumps(data, indent=2))
    return data


async def read_otp_from_redis() -> str | None:
    """Read the OTP from Redis (stored at otp:auth:board_registration:{BOARD_ID})."""
    import redis.asyncio as aioredis
    r = aioredis.from_url("redis://localhost:6379", decode_responses=True)
    key = f"otp:auth:board_registration:{BOARD_ID}"
    raw = await r.get(key)
    await r.aclose()
    if not raw:
        log_fail("Read OTP from Redis — key not found (expired before read?)")
        return None
    data = json.loads(raw)
    otp = data["otp"]
    log_pass(f"Read OTP from Redis: {otp}")
    return otp


async def step2_verify_otp(otp: str) -> dict | None:
    """POST /api/v1/device/register/verify — verify OTP, get verification_token."""
    async with httpx.AsyncClient() as c:
        resp = await c.post(
            f"{BASE_URL}/api/v1/device/register/verify",
            json={"smart_board_id": BOARD_ID, "otp": otp},
        )
    if resp.status_code != 200:
        log_fail("Step 2: Verify OTP", f"Status {resp.status_code}: {resp.text}")
        return None
    data = resp.json()
    if data.get("verification_token"):
        log_pass(f"Step 2: OTP verified, verification_token received (len={len(data['verification_token'])})")
    else:
        log_fail("Step 2: Missing verification_token", json.dumps(data, indent=2))
    return data


def build_hardware_metadata() -> dict:
    """Simulate the hardware metadata the SmartBoard app would collect."""
    return {
        "brand": "TIMI",
        "model": "Mi NoteBook Pro",
        "os_name": "Windows",
        "os_version": "Microsoft Windows 11 Home Single Language",
        "motherboard_serial": "MMG5S000010861A4P00CG",
        "cpu_id": "BFEBFBFF000806C1",
        "cpu_model": "11th Gen Intel(R) Core(TM) i5-11300H @ 3.10GHz",
        "mac_address": "00:91:9E:46:AA:5A",
        "ram_gb": 16,
        "storage_total_gb": 146.5,
        "screen_resolution": "2560x1600",
        "app_version": "5.4.0+1",
        "cpu_cores": 4,
        "storage_type": "SSD",
        "firmware_version": "RMATG4B1P0D0D",
    }


async def step3_complete(id_token: str, hardware_id: str, verification_token: str, metadata: dict) -> dict | None:
    """POST /api/v1/device/register/complete — bind hardware, get custom_token."""
    async with httpx.AsyncClient() as c:
        resp = await c.post(
            f"{BASE_URL}/api/v1/device/register/complete",
            headers={"Authorization": f"Bearer {id_token}", "Content-Type": "application/json"},
            json={
                "smart_board_id": BOARD_ID,
                "hardware_id": hardware_id,
                "verification_token": verification_token,
                "metadata": metadata,
            },
        )
    if resp.status_code != 200:
        log_fail("Step 3: Complete registration", f"Status {resp.status_code}: {resp.text}")
        return None
    data = resp.json()
    checks = [
        ("custom_token present", bool(data.get("custom_token"))),
        ("is_registered == true", data.get("is_registered") is True),
        ("classroom_id present", bool(data.get("classroom_id"))),
        ("room_name present", bool(data.get("room_name"))),
        ("capacity present", data.get("capacity") is not None),
    ]
    all_ok = True
    for label, ok in checks:
        if ok:
            log_pass(f"Step 3: {label}={data.get('custom_token', '(set)') if 'custom_token' in label else data.get(label.split(' ')[0], '(set)')}")
        else:
            log_fail(f"Step 3: {label} FAILED")
            all_ok = False
    if all_ok:
        log_pass("Step 3: Complete registration — all fields present and correct")
    return data


async def verify_firestore_doc(expected_hardware_id: str) -> bool:
    """Verify Firestore smart_boards doc after registration."""
    from google.cloud.firestore import AsyncClient
    db = AsyncClient()
    doc = await db.collection("smart_boards").document(BOARD_ID).get()
    if not doc.exists:
        log_fail("Firestore: Board doc not found")
        return False
    data = doc.to_dict()
    checks = [
        ("is_registered == True", data.get("is_registered") is True),
        ("hardware_id set", data.get("hardware_id") == expected_hardware_id),
        ("status == ACTIVE", data.get("status") == "ACTIVE"),
        ("hardware_details stored", bool(data.get("hardware_details"))),
    ]
    all_ok = True
    for label, ok in checks:
        if ok:
            log_pass(f"Firestore: {label}")
        else:
            log_fail(f"Firestore: {label} FAILED")
            all_ok = False
    await db.close()
    return all_ok


async def verify_board_ready_endpoint(id_token: str) -> bool:
    """Verify the board can now access protected endpoints using Firebase ID token."""
    async with httpx.AsyncClient() as c:
        resp = await c.get(
            f"{BASE_URL}/api/v1/board/ready",
            headers={"Authorization": f"Bearer {id_token}"},
        )
    if resp.status_code == 200:
        data = resp.json()
        log_pass(f"Board /ready: authenticated OK — status={data.get('status')}, board_id={data.get('board_id')}")
        return True
    log_fail("Board /ready", f"Status {resp.status_code}: {resp.text}")
    return False


async def cleanup(expected_hardware_id: str):
    """Reset the board doc back to pre-registration state so tests can be re-run."""
    from google.cloud.firestore import AsyncClient, SERVER_TIMESTAMP
    db = AsyncClient()
    doc_ref = db.collection("smart_boards").document(BOARD_ID)

    # Delete the secondary hardware_id document
    hw_doc = db.collection("smart_boards").document(expected_hardware_id)
    if (await hw_doc.get()).exists:
        await hw_doc.delete()

    # Reset board doc
    await doc_ref.set({
        "is_registered": False,
        "hardware_id": None,
        "fingerprint": None,
        "registered_at": SERVER_TIMESTAMP,
    }, merge=True)
    await db.close()
    print("  ♻️  Cleanup: Board doc reset to pre-registration state")


async def main():
    global PASS, FAIL
    print("\n═══════════════════════════════════════════════════")
    print("  SmartBoard Registration Flow — E2E Test")
    print("═══════════════════════════════════════════════════\n")

    suffix = os.urandom(4).hex()
    hardware_id = f"test_{suffix}_{int(time.time())}"

    # Step 0: Firebase sign-in
    print("─── Step 0: Firebase Authentication ───")
    id_token = await firebase_sign_in()
    if not id_token:
        print("\n❌ TEST FAILED — cannot continue without Firebase auth")
        sys.exit(1)

    # Step 1: Initiate registration
    print("\n─── Step 1: Initiate Registration ───")
    step1_data = await step1_initiate(id_token)
    if not step1_data:
        print("\n❌ TEST FAILED — cannot continue without Step 1 response")
        await cleanup(hardware_id)
        sys.exit(1)

    # Read OTP from Redis (must be quick — 30s TTL)
    print("\n─── Step 1b: Read OTP from Redis ───")
    await asyncio.sleep(1)
    otp = await read_otp_from_redis()
    if not otp:
        print("\n⚠️  OTP not found in Redis — if it expired, try again")
        await cleanup(hardware_id)
        sys.exit(1)

    # Step 2: Verify OTP
    print("\n─── Step 2: Verify OTP ───")
    step2_data = await step2_verify_otp(otp)
    if not step2_data:
        await cleanup(hardware_id)
        sys.exit(1)
    verification_token = step2_data["verification_token"]

    # Step 3: Complete registration
    print("\n─── Step 3: Complete Registration (Hardware Binding) ───")
    metadata = build_hardware_metadata()
    # The hardware_id the app sends is typically a hash of BIOS + CPU + MAC
    hashed_hardware_id = f"sim_{suffix}"
    step3_data = await step3_complete(id_token, hashed_hardware_id, verification_token, metadata)
    if not step3_data:
        await cleanup(hashed_hardware_id)
        sys.exit(1)

    custom_token = step3_data.get("custom_token")

    # Verify Firestore doc
    print("\n─── Verification: Firestore Document ───")
    firestore_ok = await verify_firestore_doc(hashed_hardware_id)

    # Verify protected endpoint
    print("\n─── Verification: Protected Endpoint ───")
    ready_ok = await verify_board_ready_endpoint(id_token)

    # Summary
    print(f"\n═══════════════════════════════════════════════════")
    print(f"  RESULTS:  ✅ {PASS} passed  |  ❌ {FAIL} failed")
    print(f"═══════════════════════════════════════════════════")

    # Cleanup
    print(f"\n─── Cleanup ───")
    await cleanup(hashed_hardware_id)

    if FAIL > 0:
        sys.exit(1)

    print("\n  🎉 All tests passed!\n")


if __name__ == "__main__":
    asyncio.run(main())
