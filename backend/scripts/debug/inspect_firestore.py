import json

import firebase_admin
from firebase_admin import credentials, firestore


def inspect_firestore():
    try:
        cred = credentials.Certificate("backend/serviceAccountKey.json")
        firebase_admin.initialize_app(cred)
        db = firestore.client()

        collections = ["ActiveSessions", "classrooms", "students", "student_attendance"]
        schema = {}

        for coll_name in collections:
            docs = list(db.collection(coll_name).limit(1).stream())
            if docs:
                schema[coll_name] = docs[0].to_dict()
            else:
                schema[coll_name] = "No documents found"

        print(json.dumps(schema, indent=2, default=str))

    except Exception as e:
        print(f"Error: {e}")


if __name__ == "__main__":
    inspect_firestore()
