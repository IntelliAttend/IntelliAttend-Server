import asyncio
import logging
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())

logging.basicConfig(level=logging.DEBUG)
logger = logging.getLogger(__name__)


async def check_db():
    print("Checking Firestore...")
    try:
        from app.core.firebase import db

        print("Imported db...")
        collections = db.collections()
        print("Got collections generator...")
        async for c in collections:
            print(f"Collection: {c.id}")
            break
        print("✅ Successfully connected to Cloud Firestore.")
    except Exception as e:
        print(f"❌ Failed to connect to Firestore! Error: {e}")
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(check_db())
