import os
import sys

# Add backend to sys.path
sys.path.append(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

import firebase_admin
from firebase_admin import firestore

from app.core.firebase import initialize_firebase

if not firebase_admin._apps:
    initialize_firebase()

db = firestore.client()


def delete_collection(collection_name, batch_size=20):
    print(f"🧹 Clearing collection: {collection_name}...")
    coll_ref = db.collection(collection_name)
    docs = coll_ref.limit(batch_size).stream()
    deleted = 0

    for doc in docs:
        doc.reference.delete()
        deleted += 1

    if deleted >= batch_size:
        return delete_collection(collection_name, batch_size)

    print(f"✅ {collection_name} cleared.")


def clear_all():
    collections = [
        "campuses",
        "departments",
        "classrooms",
        "sections",
        "subjects",
        "faculty",
        "timetable_slots",
        "section_subjects",
        "students",
        "users",
        "attendance",
        "sessions",
        "active_sessions",
        "nonces",
        "rooms",
        "blocks",
        "floors",
    ]
    for coll in collections:
        delete_collection(coll)


if __name__ == "__main__":
    clear_all()
