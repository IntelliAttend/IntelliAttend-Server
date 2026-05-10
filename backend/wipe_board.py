
import asyncio
import sys
import firebase_admin
from firebase_admin import auth
from app.core.firebase import db, initialize_firebase

async def wipe_board(board_id):
    initialize_firebase()
    email = f"{board_id.lower()}@smartboard.intelliattend.com"
    
    print(f"--- Wiping all traces of {board_id} ---")
    
    # 1. Delete main record
    await db.collection('smart_boards').document(board_id).delete()
    print(f"✅ Deleted main record: {board_id}")
    
    # 2. Delete hardware bindings
    hw_query = db.collection('smart_boards').where('board_id', '==', board_id)
    async for d in hw_query.stream():
        print(f"✅ Unlinking hardware record: {d.id}")
        await db.collection('smart_boards').document(d.id).delete()
        
    # 3. Delete Firebase User
    try:
        u = auth.get_user_by_email(email)
        auth.delete_user(u.uid)
        print(f"✅ Deleted Firebase user: {email}")
    except Exception as e:
        print(f"ℹ️ Firebase user {email} not found or already deleted.")

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python3 wipe_board.py <BOARD_ID>")
    else:
        asyncio.run(wipe_board(sys.argv[1]))
