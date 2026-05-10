import asyncio
from app.core.firebase import db

async def list_infra():
    print("--- Campuses ---")
    campuses = await db.collection('campuses').get()
    for c in campuses:
        print(f"Campus: {c.id} -> {c.to_dict()}")

    print("\n--- Departments ---")
    depts = await db.collection('departments').get()
    for d in depts:
        print(f"Department: {d.id} -> {d.to_dict()}")

    print("\n--- Classrooms ---")
    rooms = await db.collection('classrooms').limit(5).get()
    for r in rooms:
        print(f"Classroom: {r.id} -> {r.to_dict()}")

if __name__ == "__main__":
    asyncio.run(list_infra())
