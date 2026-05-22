import asyncio
import sys
sys.path.insert(0, 'backend')

from app.core.firebase import db

async def check_faculty_device(email: str):
    """Check if faculty is registered and get device details"""
    
    print(f"\nChecking faculty: {email}")
    print("=" * 80)
    
    # Check in faculties collection
    faculty_doc = await db.collection("faculties").document(email).get()
    
    if not faculty_doc.exists:
        print(f"Faculty with email {email} is NOT registered in the system.")
        return
    
    faculty_data = faculty_doc.to_dict()
    print(f"Faculty is REGISTERED")
    print(f"\nBasic Information:")
    print(f"  Name: {faculty_data.get('name', 'N/A')}")
    print(f"  Email: {email}")
    print(f"  Department: {faculty_data.get('department', 'N/A')}")
    print(f"  Faculty ID: {faculty_data.get('faculty_id', 'N/A')}")
    print(f"  Phone: {faculty_data.get('phone', 'N/A')}")
    
    # Check for device information in faculty document
    print(f"\nDevice Information in Faculty Document:")
    device_info = faculty_data.get("device_info", {})
    if device_info:
        for key, value in device_info.items():
            print(f"  {key}: {value}")
    else:
        print("  No device_info field found in faculty document")
    
    # Check other possible device-related fields
    device_fields = ['device_name', 'device_id', 'device_token', 'fcm_token', 'last_device', 'devices']
    print(f"\nOther Device-Related Fields:")
    found_any = False
    for field in device_fields:
        if field in faculty_data:
            print(f"  {field}: {faculty_data[field]}")
            found_any = True
    if not found_any:
        print("  No device-related fields found")
    
    # Check if there's a separate devices collection
    print(f"\nChecking devices collection...")
    devices_query = db.collection("devices").where(filter=FieldFilter("faculty_email", "==", email))
    device_docs = []
    async for doc in devices_query.stream():
        device_docs.append({"id": doc.id, **doc.to_dict()})
    
    if device_docs:
        print(f"  Found {len(device_docs)} device(s) in devices collection:")
        for idx, device in enumerate(device_docs, 1):
            print(f"\n  Device {idx}:")
            print(f"    Device ID: {device.get('id', 'N/A')}")
            for key, value in device.items():
                if key != 'id':
                    print(f"    {key}: {value}")
    else:
        print("  No devices found in devices collection")
    
    # Check faculty_sessions or similar collections for device info
    print(f"\nChecking faculty_sessions for device info...")
    sessions_query = db.collection("faculty_sessions").where(filter=FieldFilter("faculty_email", "==", email)).limit(5)
    session_docs = []
    async for doc in sessions_query.stream():
        session_docs.append({"id": doc.id, **doc.to_dict()})
    
    if session_docs:
        print(f"  Found {len(session_docs)} recent session(s):")
        for idx, session in enumerate(session_docs, 1):
            print(f"\n  Session {idx}:")
            print(f"    Device: {session.get('device_name', session.get('device_info', 'N/A'))}")
            print(f"    Login Time: {session.get('login_time', 'N/A')}")
    else:
        print("  No sessions found")
    
    print("\n" + "=" * 80)

if __name__ == "__main__":
    from google.cloud.firestore import FieldFilter
    email = "fac03@mrcet.ac.in"
    asyncio.run(check_faculty_device(email))
