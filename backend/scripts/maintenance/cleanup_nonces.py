"""
Cleanup Script for Expired Nonces
Run this periodically (e.g., via Cloud Scheduler) to keep the nonces collection small.
"""

import asyncio
import os
import sys

# Add backend to path
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.repositories.nonce_repository import NonceRepository
from app.core.firebase import initialize_firebase

async def main():
    print("🧹 Cleaning up expired nonces...")
    try:
        # Ensure firebase is initialized
        initialize_firebase()
        
        repo = NonceRepository()
        deleted = await repo.cleanup_expired_nonces()
        print(f"✅ Cleanup complete. Deleted {deleted} nonces.")
    except Exception as e:
        print(f"❌ Error during cleanup: {e}")

if __name__ == "__main__":
    asyncio.run(main())
