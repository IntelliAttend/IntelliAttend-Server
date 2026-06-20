
import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())


async def check_active_section_sessions():
    class_id = "CSE_A_2026"
    print(f"🔍 Checking 'ActiveSessions' for class_id='{class_id}' AND status='active':")
    print(f"Found {len(docs)} active sessions.")
    for doc in docs:
        print(f"📄 {doc.id}: {doc.to_dict()}")

if __name__ == "__main__":
    asyncio.run(check_active_section_sessions())
