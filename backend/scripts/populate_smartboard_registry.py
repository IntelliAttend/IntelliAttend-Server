import asyncio
import os
import sys
from datetime import datetime

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db

DEVICE_REGISTRY_DATA = {
    "device_registry": [
        {
            "device_id": "board_cse4_4215",
            "allocation": {
                "department_id": "CSE_AIML",
                "default_section_id": "ci_2025_a",
                "room_id": "room_4215",
            },
            "hardware_fingerprint": {
                "windows_device_id": "CB972975-7ABE-447A-9C47-1465C21B7982",
                "hostname": "CSE4-4215",
                "display_resolution": "3840x2160",
                "os_environment": "Windows 10 IoT Enterprise LTSC",
                "os_build": "19044.7058",
                "manufacturer": "MAXHUB",
            },
            "capabilities": {"supports_ble_beacons": True, "kiosk_mode_enabled": True},
            "status": "active",
            "last_ping_timestamp": None,
        }
    ]
}


async def run():
    print("🚀 Registering SmartBoard hardware in device_registry...")

    for device in DEVICE_REGISTRY_DATA["device_registry"]:
        room_id = device["allocation"]["room_id"]

        # 1. Ensure the Classroom exists for this board
        classroom_ref = db.collection("classrooms").document(room_id)
        classroom_doc = await classroom_ref.get()

        if not classroom_doc.exists:
            print(f"📦 Creating classroom document for {room_id}...")
            await classroom_ref.set(
                {
                    "classroom_id": room_id,
                    "room_number": room_id.replace("room_", ""),
                    "building": "Block 4",
                    "campus_id": "mrcet_main",
                    "capacity": 70,
                    "smartboard_id": device["device_id"],
                    "created_at": datetime.now(),
                }
            )
        else:
            print(f"✅ Classroom {room_id} already exists. Linking smartboard_id.")
            await classroom_ref.update({"smartboard_id": device["device_id"]})

        # 2. Register the Hardware Fingerprint
        # Using windows_device_id as the unique key for board registry
        registry_id = device["hardware_fingerprint"]["windows_device_id"]
        await db.collection("device_registry").document(registry_id).set(
            {
                "device_id": device["device_id"],
                "type": "smartboard",
                "allocation": device["allocation"],
                "hardware_fingerprint": device["hardware_fingerprint"],
                "capabilities": device["capabilities"],
                "status": device["status"],
                "created_at": datetime.now(),
                "last_ping_timestamp": None,
            },
            merge=True,
        )
        print(f"✨ Registered SmartBoard: {device['device_id']} (ID: {registry_id})")

    print("\n📊 Final Summary:")
    print("   Collection: device_registry")
    print("   Hardware: MAXHUB 4K SmartBoard")
    print("   Security: Windows Device ID Binding Complete")


if __name__ == "__main__":
    asyncio.run(run())
