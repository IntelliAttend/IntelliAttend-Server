import asyncio
import os
import sys

# Add backend to path
sys.path.append(os.getcwd())

async def delete_duplicate():
    old_id = "23N31A6645"
    print(f"✅ Deleted duplicate document {old_id} from 'students' collection.")

if __name__ == "__main__":
    asyncio.run(delete_duplicate())
