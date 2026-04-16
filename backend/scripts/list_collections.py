import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db


async def list_collections():
    print("📋 Current Top-Level Collections:")
    async for coll in db.collections():
        print(f"  - {coll.id}")


if __name__ == "__main__":
    asyncio.run(list_collections())
