import json
import logging
import os
from datetime import datetime

import firebase_admin
from firebase_admin import credentials, firestore

# Setup logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


def json_serial(obj):
    """JSON serializer for objects not serializable by default json code"""
    if isinstance(obj, datetime):
        return obj.isoformat()
    raise TypeError("Type %s not serializable" % type(obj))


def inspect_database():
    # Path to service account key
    base_dir = "/Users/balaseetharamanjaneyulu/Dev/IntelliAttend/backend"
    key_path = os.path.join(base_dir, "serviceAccountKey.json")

    # Initialize Firebase
    try:
        if not firebase_admin._apps:
            if os.path.exists(key_path):
                cred = credentials.Certificate(key_path)
                firebase_admin.initialize_app(cred)
                logger.info("Initialized with serviceAccountKey.json")
            else:
                firebase_admin.initialize_app()
                logger.info("Initialized with default credentials")
    except Exception as e:
        logger.error(f"Failed to initialize Firebase: {e}")
        return

    db = firestore.client()

    # Use list_collections to find EVERYTHING
    collections = db.collections()

    print("\n" + "=" * 60)
    print("      INTELLIATTEND FIRESTORE DEEP AUDIT")
    print("=" * 60)

    found_any = False
    for coll in collections:
        found_any = True
        print(f"\n📂 Collection: {coll.id}")
        docs = list(coll.limit(2).stream())  # Just get first 2 for structure review

        if not docs:
            print("   (Empty Collection)")
            continue

        print(f"   Count: {len(list(coll.stream()))} documents (Total)")
        for doc in docs:
            print(f"   📄 Document ID: {doc.id}")
            data = doc.to_dict()
            print("   Schema Reference:")
            print(json.dumps(data, indent=6, default=json_serial))
            print("   " + "-" * 30)

    if not found_any:
        print("\n⚠️  No collections found. Database is completely clean.")

    print("\n" + "=" * 60 + "\n")


if __name__ == "__main__":
    inspect_database()
