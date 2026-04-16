import os
import sys

import requests

# Add backend to path
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

API_BASE = "http://localhost:8000/api/v1"


def test_provisioning_flow():
    print("🚀 Starting Infrastructure Provisioning Test...")

    # 1. Login as Super Admin (from init script)
    print("\n🔹 Authenticating...")
    auth_payload = {
        "username": "superadmin@intelliattend.com",
        "password": "SuperSecurePass123!#",
        "role": "super_admin",
    }
    try:
        res = requests.post(f"{API_BASE}/auth/login", json=auth_payload)
        res.raise_for_status()
        token = res.json()["access_token"]
        print("✅ Authenticated")
    except Exception as e:
        print(f"❌ Login Failed: {res.text if 'res' in locals() else e}")
        return

    # 2. Try Provisioning WITHOUT Header (Should Fail)
    print("\n🔹 Testing Mode Enforcement (Expecting Failure)...")
    headers = {"Authorization": f"Bearer {token}"}
    room_payload = {
        "room_number": "101",
        "block_id": "BLOCK_A",
        "floor": 1,
        "capacity": 60,
        "center_gps": {"latitude": 17.123, "longitude": 78.123},
        "trusted_wifi_aps": [
            {"ssid": "Campus_WiFi", "bssid": "00:11:22:33:44:55", "signal_strength": -50}
        ],
        "trusted_ble_beacons": [
            {
                "uuid": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
                "major": 1,
                "minor": 1,
                "rssi_at_1m": -60,
            }
        ],
    }

    res = requests.post(
        f"{API_BASE}/infra/rooms/provision/test_college", headers=headers, json=room_payload
    )
    if res.status_code == 409:
        print("✅ Access correctly denied (Missing X-App-Mode header)")
    else:
        print(f"❌ Unexpected status: {res.status_code} {res.text}")

    # 3. Try Provisioning WITH Header (Should Succeed)
    print("\n🔹 Testing Provisioning with INFRA Mode...")
    headers["X-App-Mode"] = "infra"

    try:
        res = requests.post(
            f"{API_BASE}/infra/rooms/provision/test_college", headers=headers, json=room_payload
        )
        if res.status_code == 201:
            print(f"✅ Room Provisioned: {res.json()['room_id']}")
        else:
            print(f"❌ Provisioning Failed: {res.text}")
    except Exception as e:
        print(f"❌ Error: {e}")


if __name__ == "__main__":
    test_provisioning_flow()
