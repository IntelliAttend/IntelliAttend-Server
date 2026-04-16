import asyncio
import random
import time
from datetime import UTC, datetime

import httpx

from app.utils.totp_validator import TOTPValidator

BASE_URL = "http://localhost:8000/api/v1"


async def stress_test_vault_sync():
    print("\n" + "!" * 60)
    print("🔥 STARTING VAULT SYNC STRESS & RELIABILITY TEST")
    print("!" * 60)

    async with httpx.AsyncClient(timeout=60.0) as client:
        # 1. Initiate Session
        print("\nStep 1: Setting up session...")
        # For test, we use our generate script logic or a manual one
        # To be fast, let's just trigger a session create internally then get secret
        from app.services.session_service import SessionService

        session_service = SessionService()
        session_init = await session_service.create_session(
            faculty_id="faculty_kannaiah", course_id="R22A6602"
        )
        session_id = session_init["session_id"]
        otp = session_init["otp"]

        # Now link it to get the secret
        link_resp = await client.post(f"{BASE_URL}/board/session/initiate", json={"otp": otp})
        handshake = link_resp.json()["data"]
        secret = handshake["session_secret"]
        print(f"✅ Session Ready: {session_id}, Secret: {secret[:5]}...")

        # 2. Simulate Massive Batch (100 students)
        print("\nStep 2: Simulating 100 offline scans...")
        queued_scans = []
        for i in range(100):
            stu_id = f"STU_STRESS_{i:03d}"
            # Simulate historical timestamps within the last 5 minutes
            offset_ms = random.randint(0, 300000)
            ts_ms = int(datetime.now(UTC).timestamp() * 1000) - offset_ms

            # Generate valid TOTP hash for that timestamp
            token_hash = TOTPValidator.generate_token(secret, ts_ms)

            queued_scans.append(
                {
                    "student_id": stu_id,
                    "hash": token_hash,
                    "timestamp": datetime.fromtimestamp(ts_ms / 1000, UTC).isoformat(),
                }
            )

        # 3. Push to Vault Sync
        print("🚀 Pushing batch to /board/sync/vault...")
        start_time = time.time()
        sync_resp = await client.post(
            f"{BASE_URL}/board/sync/vault",
            json={"session_id": session_id, "queued_scans": queued_scans},
        )
        duration = time.time() - start_time

        if sync_resp.status_code == 200:
            result = sync_resp.json()
            success_count = sum(1 for r in result["results"] if r["status"] == "success")
            fail_count = sum(1 for r in result["results"] if r["status"] == "failed")
            print(f"✅ Sync Finished in {duration:.2f}s")
            print(f"📊 Results: {success_count} Success, {fail_count} Failed")

            if fail_count > 0:
                print("❌ Sample Error:", result["results"][-1].get("error"))
        else:
            print(f"❌ Batch Sync Failed with Status {sync_resp.status_code}: {sync_resp.text}")

        # 4. Reliability: Immediate Resync (Duplicate Check)
        print("\nStep 3: Testing Idempotency (Resending same batch)...")
        resync_resp = await client.post(
            f"{BASE_URL}/board/sync/vault",
            json={"session_id": session_id, "queued_scans": queued_scans[:10]},  # Small slice
        )
        resync_result = resync_resp.json()
        dupe_fails = sum(
            1 for r in resync_result["results"] if "DUPLICATE" in str(r.get("error", ""))
        )
        print(f"✅ Properly caught {dupe_fails} duplicates out of 10.")

    print("\n" + "!" * 60)
    print("🏁 TEST COMPLETE")
    print("!" * 60 + "\n")


if __name__ == "__main__":
    asyncio.run(stress_test_vault_sync())
