
import asyncio
from app.core.firebase import db, initialize_firebase

async def inspect_board():
    initialize_firebase()
    board_id = "IASB-4102"
    print(f"--- Inspecting SmartBoard: {board_id} ---")
    
    doc_ref = db.collection('smart_boards').document(board_id)
    doc = await doc_ref.get()
    
    if not doc.exists:
        print(f"❌ Error: Board {board_id} not found.")
        return
        
    data = doc.to_dict()
    print("\n[Registration Details]")
    print(f"Board ID:       {data.get('board_id')}")
    print(f"Firebase UID:   {data.get('firebase_uid')}")
    print(f"Status:         {data.get('status')}")
    print(f"Is Registered:  {data.get('is_registered')}")
    print(f"Room ID:        {data.get('classroom_id')}")
    print(f"Room Name:      {data.get('room_name')}")
    print(f"Admin Email:    {data.get('it_admin_email')}")
    
    print("\n[Hardware Identity]")
    print(f"Hardware ID:    {data.get('hardware_id')}")
    print(f"Fingerprint:    {data.get('fingerprint')}")
    
    print("\n[Timestamps]")
    print(f"Provisioned At: {data.get('provisioned_at')}")
    print(f"Registered At:  {data.get('registered_at')}")
    print(f"Last Seen:      {data.get('last_seen_at')}")
    
    # Check if there's a primary record keyed by hardware_id
    hw_id = data.get('hardware_id')
    if hw_id:
        print(f"\n--- Primary Hardware Record (DocID: {hw_id}) ---")
        hw_doc = await db.collection('smart_boards').document(hw_id).get()
        if hw_doc.exists:
            print("✅ Primary record verified.")
            hw_data = hw_doc.to_dict()
            # print(f"  Full Data: {hw_data}")
        else:
            print("❌ Primary record missing!")

if __name__ == "__main__":
    asyncio.run(inspect_board())
