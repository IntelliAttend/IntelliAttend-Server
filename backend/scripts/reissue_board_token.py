#!/usr/bin/env python3
"""
SmartBoard Token Re-issuer
Finds the board in Firestore by device fingerprint and issues a fresh access token.
The board can then use this token to authenticate.
"""

import asyncio
import sys
import os

# Add backend to path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

async def main():
    # Initialize Firebase/Firestore
    from app.core.security import create_access_token
    from app.services.board.smartboard_service import SmartBoardService

    device_fingerprint = "24b7fc146fc07bb785558998dbc2848b26b6e93629f3cc05299ac4223fb209df"

    # 1. Find the board in Firestore by fingerprint
    
    if not board_doc.exists:
        print(f"❌ Board not found for fingerprint: {device_fingerprint}")
        # Try searching by fingerprint field
        if docs:
            board_doc = docs[0]
        else:
            print("❌ Board not found in any registration.")
            sys.exit(1)

    board_data = board_doc.to_dict()
    
    print(f"✅ Board found:")
    print(f"   Board ID: {board_id}")

        print("✅ Board activated.")

    # 2. Generate fresh access token
    access_token = create_access_token(
        data={
            "board_id": board_id,
            "fingerprint": device_fingerprint,
            "type": "board_access",
        }
    )

    print(f"\n✅ Fresh access token generated:")
    print(f"   Token: {access_token}")
    print(f"\n📋 Use this in the Authorization header:")
    print(f"   Authorization: Bearer {access_token}")
    print(f"\n🔄 Or send to the board manually and restart the heartbeat.")

if __name__ == "__main__":
    asyncio.run(main())
