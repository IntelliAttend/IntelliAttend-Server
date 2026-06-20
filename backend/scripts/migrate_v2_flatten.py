import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))



async def migrate_sessions():
    print("🚀 Migrating sessions...")
    count = 0
    async for doc in docs:
        data = doc.to_dict()
        updates = {}

        # Flatten expected_location
        if "expected_location" in data:
            loc = data["expected_location"]

        # Ensure flat smartboard_id, wifi_router_id, bluetooth_beacon_id
        if "devices" in data:
            dev = data["devices"]

        if updates:
            # We don't delete old keys for safety unless explicitly asked, but "strict flat" implies we should.
            # For this migration, we'll keep them as null or just not update them.
            # Actually, Firestore update() with delete is different.

            count += 1
    print(f"✅ Migrated {count} sessions.")


async def migrate_attendance():
    print("🚀 Migrating student_attendance...")
    count = 0
    async for doc in docs:
        data = doc.to_dict()
        updates = {}

        # Flatten trust_breakdown
        if "trust_breakdown" in data:
            tb = data["trust_breakdown"]



        # Flatten location_metadata
        if "location_metadata" in data:
            lm = data["location_metadata"]
            if isinstance(lm, dict):
                if isinstance(gps, dict):

                if isinstance(wifi, dict):
                        "bssid"
                    )
                elif isinstance(wifi, list) and len(wifi) > 0:
                    # If it's a list of scans, take the first one or most relevant
                    first_wifi = wifi[0]
                    if isinstance(first_wifi, dict):
                            "location_wifi_bssid"

                if isinstance(ble, list):
                    updates["location_bluetooth_beacons"] = [
                    ]



        if updates:
            count += 1
    print(f"✅ Migrated {count} attendance records.")


async def migrate_classrooms():
    print("🚀 Migrating classrooms...")
    count = 0
    async for doc in docs:
        data = doc.to_dict()
        updates = {}

        # Flatten coordinates
        if "coordinates" in data:
            coords = data["coordinates"]



        # Flatten devices
        if "devices" in data:
            dev = data["devices"]



        if updates:
            count += 1
    print(f"✅ Migrated {count} classrooms.")


async def migrate_device_registry():
    print("🚀 Migrating device_registry...")
    count = 0
    async for doc in docs:
        data = doc.to_dict()
        updates = {}

        # Flatten allocation
        if "allocation" in data:
            alloc = data["allocation"]



        # Flatten hardware_fingerprint
        if "hardware_fingerprint" in data:
            hw = data["hardware_fingerprint"]



        # Flatten capabilities
        if "capabilities" in data:
            cap = data["capabilities"]



        if updates:
            count += 1
    print(f"✅ Migrated {count} device registry entries.")


async def migrate_students():
    print("🚀 Migrating students...")
    count = 0
    async for doc in docs:
        data = doc.to_dict()
        updates = {}

        # Flatten emergency_contact
        if "emergency_contact" in data:
            ec = data["emergency_contact"]



        if updates:
            count += 1
    print(f"✅ Migrated {count} student records.")


async def run():
    print("🔥 Starting V2 Schema Flattening Migration...")
    await migrate_sessions()
    await migrate_attendance()
    await migrate_classrooms()
    await migrate_device_registry()
    await migrate_students()
    print("✨ Migration Complete!")


if __name__ == "__main__":
    asyncio.run(run())
