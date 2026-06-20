import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())



async def check_session():
    print("🔬 Checking 'active_sessions' for MOCK_SESSION_SAT...")
    if doc.exists:
        print(f"✅ Found: {doc.to_dict()}")
    else:
        print("❌ NOT FOUND")


if __name__ == "__main__":
    asyncio.run(check_session())
