import time
import itertools
import logging
import random
import os
from datetime import datetime, timedelta
from firebase_admin import firestore, initialize_app, credentials
from dotenv import load_dotenv

# Load credentials from backend/.env
env_path = os.path.join("backend", ".env")
load_dotenv(dotenv_path=env_path)

# Adjust path if relative
creds_path = os.getenv("GOOGLE_APPLICATION_CREDENTIALS")
if creds_path and not os.path.isabs(creds_path):
    os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = os.path.join("backend", creds_path)

# --- CONFIGURATION ---
CLASSROOM_ID = "room_4208"
SECTION_ID = "ci_2025_a"
FACULTY_ID = "FAC03"
FACULTY_EMAIL = "fac03@mrcet.ac.in"
# Friday Slot 1 (9:30 AM)
SLOT_ID = f"slot_{SECTION_ID}_fri_1" 

WARGAME_DURATION_HRS = 24
TIMETABLE_CHANGE_INTERVAL = 300  # 5 minutes
LOG_FILE = "timetable_wargame.log"

# --- TOMORROW'S DYNAMIC SUBJECTS ---
SUBJECT_POOL = [
    {"id": "KRR4208", "name": "Knowledge Representation and Reasoning"},
    {"id": "SLD4208", "name": "Scripting Language Development"},
    {"id": "BDD4208", "name": "Big Data Development"},
    {"id": "IOT4208", "name": "Internet of Things (IoT)"}
]

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(message)s',
    handlers=[logging.FileHandler(LOG_FILE), logging.StreamHandler()]
)

def initialize_firebase():
    try:
        initialize_app()
        return firestore.client()
    except Exception as e:
        logging.error(f"Firebase Init Failed: {e}")
        exit(1)

def update_timetable_and_session(db):
    # Pick a random subject from the wargame pool
    sub = random.choice(SUBJECT_POOL)
    logging.info(f"🔄 SHIFTING TIMETABLE: Slot {SLOT_ID} is now -> {sub['name']}")

    # 1. Update the Timetable Slot (The Source of Truth)
    db.collection("timetable_slots").document(SLOT_ID).set({
        "section_id": SECTION_ID,
        "subject_id": sub["id"],
        "subject_name": sub["name"], # Denormalized for app speed
        "faculty_ids": [FACULTY_ID],
        "classroom_id": CLASSROOM_ID,
        "day_of_week": "Friday",
        "slot_number": 1,
        "start_time": "09:30",
        "end_time": "10:30",
        "is_lab": False,
        "last_modified": firestore.SERVER_TIMESTAMP
    }, merge=True)

    # 2. Update the Active Session (What the Board/Apps are live-listening to)
    db.collection("ActiveSessions").document(CLASSROOM_ID).set({
        "course_name": sub["name"],
        "subject_id": sub["id"],
        "faculty_id": FACULTY_ID,
        "faculty_name": "Dr. Gurunadham",
        "faculty_email": FACULTY_EMAIL,
        "status": "active",
        "sessionId": CLASSROOM_ID,
        "smart_board_id": "IASB-4208",
        "last_sync": firestore.SERVER_TIMESTAMP,
        "timetable_slot_id": SLOT_ID
    }, merge=True)

def main():
    db = initialize_firebase()
    start_time = datetime.now()
    end_time = start_time + timedelta(hours=WARGAME_DURATION_HRS)
    
    logging.info(f"🚀 TIMETABLE WARGAME START: Targeting {CLASSROOM_ID} for Friday 9:30 AM Slot")
    
    last_change = 0

    try:
        while datetime.now() < end_time:
            now = time.time()
            if now - last_change >= TIMETABLE_CHANGE_INTERVAL:
                update_timetable_and_session(db)
                last_change = now
            time.sleep(10)
    except KeyboardInterrupt:
        logging.info("Wargame stopped.")
    finally:
        logging.info("Wargame finished.")

if __name__ == "__main__":
    main()
