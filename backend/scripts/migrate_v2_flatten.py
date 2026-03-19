import asyncio
import os
import sys
from datetime import datetime

# Add project root to path
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.firebase import db

async def migrate_sessions():
    print("🚀 Migrating sessions...")
    docs = db.collection("sessions").stream()
    count = 0
    async for doc in docs:
        data = doc.to_dict()
        updates = {}
        
        # Flatten expected_location
        if "expected_location" in data:
            loc = data["expected_location"]
            updates["expected_latitude"] = loc.get("latitude")
            updates["expected_longitude"] = loc.get("longitude")
            updates["expected_radius_meters"] = loc.get("radius_meters", 50)
            
        # Ensure flat smartboard_id, wifi_router_id, bluetooth_beacon_id
        if "devices" in data:
            dev = data["devices"]
            updates["smartboard_id"] = dev.get("smartboard_id")
            updates["wifi_router_id"] = dev.get("wifi_router_id")
            updates["bluetooth_beacon_id"] = dev.get("bluetooth_beacon_id")
            
        if updates:
            # We don't delete old keys for safety unless explicitly asked, but "strict flat" implies we should.
            # For this migration, we'll keep them as null or just not update them.
            # Actually, Firestore update() with delete is different.
            from google.cloud.firestore import DELETE_FIELD
            updates["expected_location"] = DELETE_FIELD
            updates["devices"] = DELETE_FIELD
            await doc.reference.update(updates)
            count += 1
    print(f"✅ Migrated {count} sessions.")

async def migrate_attendance():
    print("🚀 Migrating student_attendance...")
    docs = db.collection("student_attendance").stream()
    count = 0
    async for doc in docs:
        data = doc.to_dict()
        updates = {}
        
        # Flatten trust_breakdown
        if "trust_breakdown" in data:
            tb = data["trust_breakdown"]
            updates["trust_qr_score"] = tb.get("qr")
            updates["trust_gps_score"] = tb.get("gps")
            updates["trust_wifi_score"] = tb.get("wifi")
            updates["trust_ble_score"] = tb.get("ble")
            updates["trust_gps_distance"] = tb.get("gps_distance")
            updates["trust_wifi_bssid"] = tb.get("wifi_bssid")
            updates["trust_ble_beacons_matched"] = tb.get("ble_beacons_matched")
            
            from google.cloud.firestore import DELETE_FIELD
            updates["trust_breakdown"] = DELETE_FIELD

        # Flatten location_metadata
        if "location_metadata" in data:
            lm = data["location_metadata"]
            if isinstance(lm, dict):
                gps = lm.get("gps", {})
                if isinstance(gps, dict):
                    updates["location_gps_latitude"] = gps.get("latitude")
                    updates["location_gps_longitude"] = gps.get("longitude")
                    updates["location_gps_accuracy"] = gps.get("accuracy")
                
                updates["location_wifi_bssid"] = lm.get("wifi_bssid")
                wifi = lm.get("wifi")
                if isinstance(wifi, dict):
                    updates["location_wifi_bssid"] = updates.get("location_wifi_bssid") or wifi.get("bssid")
                elif isinstance(wifi, list) and len(wifi) > 0:
                    # If it's a list of scans, take the first one or most relevant
                    first_wifi = wifi[0]
                    if isinstance(first_wifi, dict):
                        updates["location_wifi_bssid"] = updates.get("location_wifi_bssid") or first_wifi.get("bssid")

                ble = lm.get("ble", [])
                if isinstance(ble, list):
                    updates["location_bluetooth_beacons"] = [
                        b.get("uuid") if isinstance(b, dict) else str(b) 
                        for b in ble if b
                    ]
                
                from google.cloud.firestore import DELETE_FIELD
                updates["location_metadata"] = DELETE_FIELD

        if updates:
            await doc.reference.update(updates)
            count += 1
    print(f"✅ Migrated {count} attendance records.")

async def migrate_classrooms():
    print("🚀 Migrating classrooms...")
    docs = db.collection("classrooms").stream()
    count = 0
    async for doc in docs:
        data = doc.to_dict()
        updates = {}
        
        # Flatten coordinates
        if "coordinates" in data:
            coords = data["coordinates"]
            updates["latitude"] = coords.get("latitude")
            updates["longitude"] = coords.get("longitude")
            
            from google.cloud.firestore import DELETE_FIELD
            updates["coordinates"] = DELETE_FIELD

        # Flatten devices
        if "devices" in data:
            dev = data["devices"]
            updates["smartboard_id"] = dev.get("smartboard_id")
            updates["wifi_router_id"] = dev.get("wifi_router_id")
            updates["bluetooth_beacon_id"] = dev.get("bluetooth_beacon_id")
            
            from google.cloud.firestore import DELETE_FIELD
            updates["devices"] = DELETE_FIELD

        if updates:
            await doc.reference.update(updates)
            count += 1
    print(f"✅ Migrated {count} classrooms.")

async def migrate_device_registry():
    print("🚀 Migrating device_registry...")
    docs = db.collection("device_registry").stream()
    count = 0
    async for doc in docs:
        data = doc.to_dict()
        updates = {}
        
        # Flatten allocation
        if "allocation" in data:
            alloc = data["allocation"]
            updates["allocation_dept_id"] = alloc.get("department_id")
            updates["allocation_section_id"] = alloc.get("default_section_id")
            updates["allocation_room_id"] = alloc.get("room_id")
            
            from google.cloud.firestore import DELETE_FIELD
            updates["allocation"] = DELETE_FIELD

        # Flatten hardware_fingerprint
        if "hardware_fingerprint" in data:
            hw = data["hardware_fingerprint"]
            updates["hw_windows_id"] = hw.get("windows_device_id")
            updates["hw_hostname"] = hw.get("hostname")
            updates["hw_resolution"] = hw.get("display_resolution")
            updates["hw_os"] = hw.get("os_environment")
            updates["hw_os_build"] = hw.get("os_build")
            updates["hw_manufacturer"] = hw.get("manufacturer")
            
            from google.cloud.firestore import DELETE_FIELD
            updates["hardware_fingerprint"] = DELETE_FIELD

        # Flatten capabilities
        if "capabilities" in data:
            cap = data["capabilities"]
            updates["cap_ble_beacons"] = cap.get("supports_ble_beacons")
            updates["cap_kiosk_mode"] = cap.get("kiosk_mode_enabled")
            
            from google.cloud.firestore import DELETE_FIELD
            updates["capabilities"] = DELETE_FIELD

        if updates:
            await doc.reference.update(updates)
            count += 1
    print(f"✅ Migrated {count} device registry entries.")

async def migrate_students():
    print("🚀 Migrating students...")
    docs = db.collection("students").stream()
    count = 0
    async for doc in docs:
        data = doc.to_dict()
        updates = {}
        
        # Flatten emergency_contact
        if "emergency_contact" in data:
            ec = data["emergency_contact"]
            updates["emergency_contact_name"] = ec.get("name")
            updates["emergency_contact_phone"] = ec.get("phone")
            updates["emergency_contact_relationship"] = ec.get("relationship")
            
            from google.cloud.firestore import DELETE_FIELD
            updates["emergency_contact"] = DELETE_FIELD
            
        if updates:
            await doc.reference.update(updates)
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
