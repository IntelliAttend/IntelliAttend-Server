import asyncio
import os
import sys

# Setup path
sys.path.insert(0, 'backend')

from dotenv import load_dotenv
env_path = os.path.join("backend", ".env")
load_dotenv(dotenv_path=env_path)

creds_path = os.getenv("GOOGLE_APPLICATION_CREDENTIALS")
if creds_path and not os.path.isabs(creds_path):
    os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = os.path.join("backend", creds_path)

from app.core.firebase import db

async def check_faculties():
    print(f"\n{'='*80}")
    print(f"CHECKING FACULTIES")
    print(f"{'='*80}\n")
    
    async for doc in db.collection("faculties").stream():
        print(f"ID: {doc.id}")
        print(f"Data: {doc.to_dict()}")
        print("-" * 40)

if __name__ == "__main__":
    asyncio.run(check_faculties())
