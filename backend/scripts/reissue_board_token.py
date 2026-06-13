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
    from app.core.firebase import db
    from app.core.security import create_access_token
    from app.services.board.smartboard_service import SmartBoardService

    device_fingerprint = "24b7fc146fc07bb785558998dbc2848b26b6e93629f3cc05299ac4223fb209df"

    # 1. Find the board in Firestore by fingerprint
    board_doc = await db.collection(SmartBoardService.COLLECTION_NAME).document(device_fingerprint).get()
    
    if not board_doc.exists:
        print(f"❌ Board not found for fingerprint: {device_fingerprint}")
        # Try searching by fingerprint field
        from google.cloud.firestore_v1.base_query import FieldFilter
        docs = [d async for d in db.collection(SmartBoardService.COLLECTION_NAME).where(
            filter=FieldFilter("fingerprint", "==", device_fingerprint)
        ).limit(1).stream()]
        if docs:
            board_doc = docs[0]
        else:
            print("❌ Board not found in any registration.")
            sys.exit(1)

    board_data = board_doc.to_dict()
    board_id = board_data.get("board_id", board_doc.id)
    
    print(f"✅ Board found:")
    print(f"   Board ID: {board_id}")
    print(f"   Classroom: {board_data.get('classroom_id')}")
    print(f"   Status: {board_data.get('status')}")
    print(f"   Device Name: {board_data.get('device_name')}")

    if board_data.get("status") != "ACTIVE":
        print(f"❌ Board status is '{board_data.get('status')}' — not ACTIVE. Activating...")
        await board_doc.reference.update({"status": "ACTIVE"})
        print("✅ Board activated.")

    # 2. Generate fresh access token
    access_token = create_access_token(
        data={
            "board_id": board_id,
            "fingerprint": device_fingerprint,
            "room_id": board_data.get("classroom_id"),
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
