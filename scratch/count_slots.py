import os
from firebase_admin import firestore, initialize_app, credentials
from google.cloud.firestore import FieldFilter
from dotenv import load_dotenv

env_path = os.path.join("backend", ".env")
load_dotenv(dotenv_path=env_path)

creds_path = os.getenv("GOOGLE_APPLICATION_CREDENTIALS")
if creds_path and not os.path.isabs(creds_path):
    os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = os.path.join("backend", creds_path)

BOARD_ID = "IASB-4208"

try:
    initialize_app()
    db = firestore.client()
    slots = db.collection("timetable_slots")\
              .where(filter=FieldFilter("smart_board_id", "==", BOARD_ID))\
              .stream()
    count = 0
    for slot in slots:
        count += 1
    print(f"Total slots for {BOARD_ID}: {count}")
except Exception as e:
    print("Error:", e)
