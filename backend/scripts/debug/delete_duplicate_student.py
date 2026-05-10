import asyncio
import os
import sys

# Add backend to path
sys.path.append(os.getcwd())

async def delete_duplicate():
    from app.core.firebase import db
    old_id = "23N31A6645"
    await db.collection("students").document(old_id).delete()
    print(f"✅ Deleted duplicate document {old_id} from 'students' collection.")

if __name__ == "__main__":
    asyncio.run(delete_duplicate())
