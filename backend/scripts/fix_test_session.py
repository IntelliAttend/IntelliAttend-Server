
import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db

async def fix_session():
    session_id = 'WzMlHhAoGGhL4E6pFMI9'
    print(f"🛠️ Fixing session {session_id} to link with SEC_REALTIME_TEST")
    await db.collection('ActiveSessions').document(session_id).update({
        'section_id': 'SEC_REALTIME_TEST',
        'class_id': 'SEC_REALTIME_TEST'
    })
    print("✅ Fixed!")

if __name__ == "__main__":
    asyncio.run(fix_session())
