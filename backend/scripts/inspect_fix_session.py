
import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db

async def inspect_and_fix():
    session_id = 'WzMlHhAoGGhL4E6pFMI9'
    doc = await db.collection('ActiveSessions').document(session_id).get()
    data = doc.to_dict()
    print(f"📄 Session {session_id} Data: {data}")
    
    # Ensure all conditions for student_service query are met
    updates = {}
    if data.get('status') != 'active':
        print(f"⚠️ Status is '{data.get('status')}', fixing to 'active'...")
        updates['status'] = 'active'
    
    if data.get('section_id') != 'SEC_REALTIME_TEST':
        print(f"⚠️ section_id is '{data.get('section_id')}', fixing to 'SEC_REALTIME_TEST'...")
        updates['section_id'] = 'SEC_REALTIME_TEST'
        
    if updates:
        await db.collection('ActiveSessions').document(session_id).update(updates)
        print("✅ Fixed!")
    else:
        print("✅ No fixes needed.")

if __name__ == "__main__":
    asyncio.run(inspect_and_fix())
