import os
from firebase_admin import firestore, initialize_app, credentials
from dotenv import load_dotenv

env_path = os.path.join("backend", ".env")
load_dotenv(dotenv_path=env_path)

creds_path = os.getenv("GOOGLE_APPLICATION_CREDENTIALS")
if creds_path and not os.path.isabs(creds_path):
    os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = os.path.join("backend", creds_path)

try:
    initialize_app()
    db = firestore.client()
    print("Successfully connected to Firestore")
    collections = db.collections()
    print("Collections:", [c.id for c in collections])
except Exception as e:
    print("Error:", e)
