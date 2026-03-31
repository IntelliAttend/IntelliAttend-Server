import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db

async def check_audit():
    user_id = "FAC03"
    print(f"🔍 Audit Log for: {user_id}")
    
    query = db.collection("audit_logs")\
              .where("actor_id", "==", user_id)\
              .order_by("timestamp", direction="DESCENDING")\
              .limit(10).stream()
    
    async for doc in query:
        d = doc.to_dict()
        print(f"📅 {d.get('timestamp')} | {d.get('action_type')} | Details: {d.get('details')}")

if __name__ == "__main__":
    asyncio.run(check_audit())
