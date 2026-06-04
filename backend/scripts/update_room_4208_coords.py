"""
Update Room 4208 GPS coordinates to: 17.5515837, 78.4693662
And ensure student 23N31A6645 is associated with class 4208.

Run: python scripts/update_room_4208_coords.py
"""

import asyncio
import os
import sys

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.firebase import db


async def verify_and_update():
    print("=" * 70)
    print("ROOM 4208 COORDINATE UPDATE & VERIFICATION")
    print("=" * 70)

    NEW_LAT = 17.5515837
    NEW_LNG = 78.4693662

    # =========================================================================
    # 1. CHECK CURRENT STATE
    # =========================================================================
    print("\n[1] CHECKING CURRENT STATE...")

    # Check rooms collection
    room_doc = await db.collection("rooms").document("room_4208").get()
    if room_doc.exists:
        rd = room_doc.to_dict()
        print(f"\n  📍 rooms/room_4208:")
        print(f"     Current lat: {rd.get('latitude')}")
        print(f"     Current lng: {rd.get('longitude')}")
        print(f"     Tolerance: {rd.get('gps_tolerance_meters')}")
    else:
        print("\n  ⚠️  rooms/room_4208 does NOT exist")

    # Check classrooms collection
    classroom_doc = await db.collection("classrooms").document("room_4208").get()
    if classroom_doc.exists:
        cd = classroom_doc.to_dict()
        coords = cd.get("coordinates", {})
        print(f"\n  📍 classrooms/room_4208:")
        print(f"     Current coordinates: {coords}")
        print(f"     Current lat (top-level): {cd.get('latitude')}")
        print(f"     Current lng (top-level): {cd.get('longitude')}")
    else:
        print("\n  ⚠️  classrooms/room_4208 does NOT exist")

    # Check student record
    student_doc = await db.collection("students").document("23N31A6645").get()
    if student_doc.exists:
        sd = student_doc.to_dict()
        print(f"\n  👤 students/23N31A6645:")
        print(f"     Name: {sd.get('name')}")
        print(f"     Roll: {sd.get('roll_number')}")
        print(f"     Class ID: {sd.get('class_id')}")
        print(f"     Section: {sd.get('section_id')}")
    else:
        print("\n  ⚠️  students/23N31A6645 does NOT exist")

    # =========================================================================
    # 2. UPDATE ROOM 4208 COORDINATES
    # =========================================================================
    print("\n\n[2] UPDATING COORDINATES TO: %.7f, %.7f..." % (NEW_LAT, NEW_LNG))

    # Update rooms collection (primary geofence source)
    if room_doc.exists:
        await db.collection("rooms").document("room_4208").update({
            "latitude": NEW_LAT,
            "longitude": NEW_LNG,
            "gps_tolerance_meters": 200,
        })
        print("  ✅ rooms/room_4208 updated")
    else:
        await db.collection("rooms").document("room_4208").set({
            "room_id": "room_4208",
            "classroom_id": "room_4208",
            "latitude": NEW_LAT,
            "longitude": NEW_LNG,
            "gps_tolerance_meters": 200,
            "campus_id": "mrcet_main",
            "block_id": "block_4",
            "floor_id": "block4_floor2",
            "status": "active",
        })
        print("  ✅ rooms/room_4208 created with new coordinates")

    # Update classrooms collection (legacy)
    if classroom_doc.exists:
        await db.collection("classrooms").document("room_4208").update({
            "coordinates": {"latitude": NEW_LAT, "longitude": NEW_LNG},
            "latitude": NEW_LAT,
            "longitude": NEW_LNG,
            "gps_override_radius": 200,
        })
        print("  ✅ classrooms/room_4208 updated")
    else:
        await db.collection("classrooms").document("room_4208").set({
            "classroom_id": "room_4208",
            "room_number": "4208",
            "building": "CI Block",
            "campus_id": "mrcet_main",
            "block_id": "block_4",
            "floor_id": "1",
            "capacity": 60,
            "coordinates": {"latitude": NEW_LAT, "longitude": NEW_LNG},
            "latitude": NEW_LAT,
            "longitude": NEW_LNG,
            "gps_override_radius": 200,
        })
        print("  ✅ classrooms/room_4208 created with new coordinates")

    # =========================================================================
    # 3. ENSURE STUDENT HAS CORRECT CLASS_ID
    # =========================================================================
    print("\n\n[3] VERIFYING STUDENT CLASS ASSOCIATION...")
    if student_doc.exists:
        current_class_id = sd.get("class_id")
        if current_class_id != "4208":
            print(f"  ⚠️  Student class_id is '{current_class_id}', updating to '4208'...")
            await db.collection("students").document("23N31A6645").update({
                "class_id": "4208",
                "block": "4",
            })
            print("  ✅ Student class_id updated to 4208")
        else:
            print("  ✅ Student already has class_id=4208")

    # =========================================================================
    # 4. VERIFY UPDATES
    # =========================================================================
    print("\n\n[4] VERIFYING UPDATES...")

    room_doc_v = await db.collection("rooms").document("room_4208").get()
    if room_doc_v.exists:
        rv = room_doc_v.to_dict()
        print(f"\n  📍 rooms/room_4208:")
        print(f"     Lat: {rv.get('latitude')}")
        print(f"     Lng: {rv.get('longitude')}")

    classroom_doc_v = await db.collection("classrooms").document("room_4208").get()
    if classroom_doc_v.exists:
        cv = classroom_doc_v.to_dict()
        print(f"\n  📍 classrooms/room_4208:")
        print(f"     Coordinates: {cv.get('coordinates')}")
        print(f"     Top-level lat: {cv.get('latitude')}")

    student_doc_v = await db.collection("students").document("23N31A6645").get()
    if student_doc_v.exists:
        sv = student_doc_v.to_dict()
        print(f"\n  👤 students/23N31A6645:")
        print(f"     Class ID: {sv.get('class_id')}")

    # =========================================================================
    # 5. GEOFENCE RESOLUTION CHECK
    # =========================================================================
    print("\n\n[5] GEOFENCE RESOLUTION (simulating fetch_room_geofence)...")
    from app.core.geofence import fetch_room_geofence

    result = await fetch_room_geofence("room_4208")
    print(f"  Result: {result}")
    if result.get("lat") == NEW_LAT and result.get("lng") == NEW_LNG:
        print("  ✅ Geofence resolves to correct coordinates!")
    else:
        lat_ok = result.get("lat") == NEW_LAT
        lng_ok = result.get("lng") == NEW_LNG
        print(f"  ⚠️  Mismatch — lat_ok={lat_ok}, lng_ok={lng_ok}")

    print("\n" + "=" * 70)
    print("UPDATE COMPLETE")
    print("=" * 70)


if __name__ == "__main__":
    asyncio.run(verify_and_update())
