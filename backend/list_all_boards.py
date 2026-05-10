import asyncio
from app.core.firebase import db

async def main():
    try:
        boards_ref = db.collection('smart_boards')
        docs = await boards_ref.get()
        
        if not docs:
            print("No SmartBoards found in the 'smart_boards' collection.")
            return

        print(f"Total SmartBoards found: {len(docs)}")
        for doc in docs:
            data = doc.to_dict()
            board_id = data.get('board_id', 'N/A')
            status = data.get('status', 'N/A')
            room = data.get('room_name', data.get('classroom_id', 'Unassigned'))
            registered = data.get('is_registered', False)
            print(f"- DocID: {doc.id} | BoardID: {board_id} | Room: {room} | Status: {status} | Registered: {registered}")
    except Exception as e:
        print(f"Error fetching boards: {e}")

if __name__ == '__main__':
    asyncio.run(main())
