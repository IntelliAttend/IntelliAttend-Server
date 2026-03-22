import asyncio
import os
import sys
import json
from datetime import datetime

sys.path.append(os.getcwd())
from app.core.firebase import db

async def inspect_registration(user_id):
    print(f"🔍 INSPECTING STUDENT REGISTRATION DATA FOR: {user_id}")
    print("=" * 60)
    
    collections = ["users", "students"]
    for coll in collections:
        doc_ref = db.collection(coll).document(user_id)
        doc = await doc_ref.get()
        
        if doc.exists:
            data = doc.to_dict()
            print(f"\n📂 Collection: {coll}")
            if "password_hash" in data:
                data["password_hash"] = "[HIDDEN_BCRYPT_HASH]"
            
            for key, value in data.items():
                if isinstance(value, datetime):
                    data[key] = value.isoformat()
            
            print(json.dumps(data, indent=4))
        else:
            print(f"\n📂 Collection: {coll} -> ❌ Document not found")

if __name__ == "__main__":
    asyncio.run(inspect_registration("23n31a6645"))
