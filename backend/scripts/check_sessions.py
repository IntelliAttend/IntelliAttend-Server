import asyncio
from app.core.firebase import db

async def check_sessions():
    print("--- Active Sessions ---")
    sessions = await db.collection('sessions').where('status', '==', 'active').get()
    for s in sessions:
        data = s.to_dict()
        print(f"Session ID: {s.id}")
        print(f"  classroom_id: {data.get('classroom_id')}")
        print(f"  session_secret: {data.get('session_secret')}")
        print(f"  course_name: {data.get('course_name')}")
        print(f"  faculty_name: {data.get('faculty_name')}")
        print(f"  status: {data.get('status')}")

if __name__ == "__main__":
    asyncio.run(check_sessions())
