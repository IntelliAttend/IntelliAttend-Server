
import asyncio
import os
import sys
import json

# Add project root to path
sys.path.append(os.getcwd())

from app.core.redis import get_redis

async def fix_redis():
    session_id = 'WzMlHhAoGGhL4E6pFMI9'
    redis_key = f"active_session:{session_id}"
    
    redis = await get_redis()
    if not redis:
        print("❌ Redis not available")
        return
        
    if not cached:
        print(f"❌ Session {session_id} not found in Redis")
        return
        
    data = json.loads(cached)
    print(f"📄 Redis Data Before: {data}")
    
    data['section_id'] = 'SEC_REALTIME_TEST'
    data['class_id'] = 'SEC_REALTIME_TEST'
    
    print("✅ Redis Updated!")
    
    # Also update Firestore one last time
        'section_id': 'SEC_REALTIME_TEST',
        'class_id': 'SEC_REALTIME_TEST'
    })
    print("✅ Firestore Updated!")

if __name__ == "__main__":
    asyncio.run(fix_redis())
