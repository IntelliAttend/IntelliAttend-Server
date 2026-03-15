import asyncio
import os
import sys

# Add backend to path
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core import firebase
from app.services.audit_service import AuditService
from app.services.config_service import ConfigService
from app.services.tenant_service import TenantService


async def verify_flow():
    print("🚀 Starting Super Admin Verification Flow...")

    # 1. Initialize
    try:
        firebase.initialize_firebase()
    except Exception as e:
        print(f"⚠️ Firebase init warning (might be already init): {e}")

    actor_id = "TEST_SUPER_ADMIN_001"

    # 2. Test Tenant Onboarding
    print("\n🔹 Testing Tenant Onboarding...")
    tenant_data = {
        "full_name": "Test Engineering College",
        "short_name": "TEST_COLLEGE",
        "contact_email": "admin@test.edu",
        "tier": "enterprise",
        "address": "123 Tech Park"
    }

    # Clean up if exists (for re-runnability)
    # Note: Real super admin can't delete easily, but for test we ignore if it fails

    try:
        tenant_id = await TenantService.onboard_tenant(tenant_data, actor_id)
        print(f"✅ Tenant Created: {tenant_id}")
    except ValueError as e:
        print(f"ℹ️ Tenant creation skipped (likely exists): {e}")

    # 3. Test Global Config Update
    print("\n🔹 Testing Global Config Update...")
    updates = {
        "qr_rotation_seconds": 3,
        "wifi_trust_strictness": "high"
    }
    new_config = await ConfigService.update_config(updates, actor_id)

    if new_config["qr_rotation_seconds"] == 3:
        print("✅ Config Update Verified")
    else:
        print("❌ Config Update Failed")

    # 4. Check Audit Logs
    print("\n🔹 Verifying Audit Logs...")
    try:
        logs = await AuditService.get_logs(limit=5, actor_id=actor_id)

        if len(logs) > 0:
            print(f"✅ Found {len(logs)} audit logs for actor {actor_id}")
            for log in logs:
                print(f"   - [{log['action_type']}] {log['resource']} {log['resource_id']}")
        else:
            print("❌ No Audit Logs Found!")
    except Exception as e:
        print(f"⚠️ Audit Log Query failed (Likely missing index): {e}")
        print("   Please create the composite index in Firebase console.")

    print("\n🎉 Verification Complete!")

if __name__ == "__main__":
    loop = asyncio.get_event_loop()
    loop.run_until_complete(verify_flow())
