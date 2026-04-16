import asyncio
import os

import google.auth
from google.cloud import firestore


async def list_collections():
    # Attempt to initialize firestore without the app config
    # This assumes GOOGLE_APPLICATION_CREDENTIALS is set in the environment
    try:
        db = firestore.AsyncClient()
        collections = db.collections()
        print("--- Firestore Collections ---")
        async for collection in collections:
            print(f"- {collection.id}")
    except Exception as e:
        print(f"Error: {e}")


if __name__ == "__main__":
    asyncio.run(list_collections())
