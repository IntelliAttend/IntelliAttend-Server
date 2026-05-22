import asyncio
import sys
import json
sys.path.insert(0, 'backend')

from app.core.firebase import db
from google.cloud.firestore import FieldFilter

async def check_faculty_devices(email: str):
    """Check all possible sources for faculty device information"""
    
    print(f"\n{'='*80}")
    print(f"FACULTY DEVICE CHECK: {email}")
    print(f"{'='*80}")
    
    # Get faculty info
    faculty_doc = await db.collection("faculties").document(email).get()
    if faculty_doc.exists:
        faculty_data = faculty_doc.to_dict()
        print(f"\nFaculty: {faculty_data.get('name', 'N/A')}")
        print(f"Email: {email}")
    
    # Check device_registry collection
    print(f"\n{'-'*80}")
    print("Checking device_registry collection...")
    
    # Try different possible field names for owner/allocated user
    possible_fields = ["current_owner", "allocated_to", "faculty_email", "user_email", "owner_email", "registered_by"]
    
    for field in possible_fields:
        try:
            query = db.collection("device_registry").where(filter=FieldFilter(field, "==", email))
            devices = []
            async for doc in query.stream():
                devices.append({"device_id": doc.id, **doc.to_dict()})
            
            if devices:
                print(f"\n  Found {len(devices)} device(s) with {field} = {email}:")
                for idx, device in enumerate(devices, 1):
                    print(f"\n  Device {idx}:")
                    print(f"    Device ID: {device.get('device_id', 'N/A')}")
                    print(f"    Device Name: {device.get('device_name', device.get('name', 'N/A'))}")
                    print(f"    Hardware Info: {device.get('hw_os', device.get('hardware_info', 'N/A'))}")
                    print(f"    Allocation Room: {device.get('allocation_room_id', 'N/A')}")
                    print(f"    Allocation Section: {device.get('allocation_section_id', 'N/A')}")
                    print(f"    Registered At: {device.get('registered_at', 'N/A')}")
                    print(f"    Last Active: {device.get('last_active', 'N/A')}")
                    # Print all fields
                    print(f"    All Fields:")
                    for key, value in device.items():
                        if key not in ['device_id']:
                            print(f"      {key}: {value}")
        except Exception as e:
            pass
    
    # Check users collection
    print(f"\n{'-'*80}")
    print("Checking users collection...")
    
    user_doc = await db.collection("users").document(email).get()
    if user_doc.exists:
        user_data = user_doc.to_dict()
        print(f"  User document exists. Data:")
        print(f"    {json.dumps(user_data, indent=4, default=str)}")
    else:
        print(f"  No user document found for {email}")
    
    # Check ActiveSessions
    print(f"\n{'-'*80}")
    print("Checking ActiveSessions collection...")
    
    try:
        sessions_query = db.collection("ActiveSessions").where(filter=FieldFilter("faculty_email", "==", email))
        sessions = []
        async for doc in sessions_query.stream():
            sessions.append({"id": doc.id, **doc.to_dict()})
        
        if sessions:
            print(f"  Found {len(sessions)} active session(s):")
            for session in sessions:
                print(f"\n    Session ID: {session.get('id', 'N/A')}")
                print(f"    Device: {session.get('device_name', session.get('device_info', 'N/A'))}")
                print(f"    Login Time: {session.get('login_time', 'N/A')}")
        else:
            print(f"  No active sessions found")
    except Exception as e:
        print(f"  Error checking ActiveSessions: {e}")
    
    # Check sessions collection
    print(f"\n{'-'*80}")
    print("Checking sessions collection...")
    
    try:
        sessions_query = db.collection("sessions").where(filter=FieldFilter("user_email", "==", email)).limit(5)
        sessions = []
        async for doc in sessions_query.stream():
            sessions.append({"id": doc.id, **doc.to_dict()})
        
        if sessions:
            print(f"  Found {len(sessions)} session(s):")
            for session in sessions:
                print(f"\n    Session ID: {session.get('id', 'N/A')}")
                print(f"    Device Info: {session.get('device_info', session.get('device_name', 'N/A'))}")
    except Exception as e:
        print(f"  Error checking sessions: {e}")
    
    print(f"\n{'='*80}")

if __name__ == "__main__":
    email = "fac03@mrcet.ac.in"
    asyncio.run(check_faculty_devices(email))
