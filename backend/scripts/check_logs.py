import asyncio
import os
import sys
from datetime import datetime
sys.path.append(os.getcwd())
from app.core.firebase import db
from google.cloud import firestore

async def main():
    print("📋 LATEST AUDIT LOGS")
    print("=" * 60)
    q = db.collection("audit_logs").order_by("timestamp", direction=firestore.Query.DESCENDING).limit(10)
    async for doc in q.stream():
        data = doc.to_dict()
        print(f"{data.get('timestamp')} | {data.get('action_type')} | {data.get('actor_id')} | {data.get('details')}")

if __name__ == "__main__":
    asyncio.run(main())
