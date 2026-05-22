import time
import itertools
import logging
import random
import os
from datetime import datetime, timedelta
from firebase_admin import firestore, initialize_app, credentials
from google.cloud.firestore import FieldFilter
from dotenv import load_dotenv

# Load credentials from backend/.env
env_path = os.path.join("backend", ".env")
load_dotenv(dotenv_path=env_path)

# Adjust path if relative
creds_path = os.getenv("GOOGLE_APPLICATION_CREDENTIALS")
if creds_path and not os.path.isabs(creds_path):
    os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = os.path.join("backend", creds_path)

# --- CONFIGURATION ---
BOARD_ID = "IASB-4208"
CLASSROOM_ID = "room_4208"
FACULTY_ID = "FAC03"
FACULTY_EMAIL = "fac03@mrcet.ac.in"
SECTION_ID = "dynamic_wargame_sec"

WARGAME_DURATION_HRS = 24
LOG_FILE = "wargame_dynamic_4208.log"

# --- NEW DYNAMIC SUBJECT DATA ---
SUBJECT_POOL = {
    "WAR-001": "Quantum Entanglement Systems",
    "WAR-002": "Cybernetic Security Protocols",
    "WAR-003": "Bio-Digital Interfaces",
    "WAR-004": "Deep Space Communication",
    "WAR-005": "Autonomous Swarm Intelligence",
    "WAR-006": "Neural Link Integration",
    "WAR-007": "Exoplanet Atmospheric Modeling",
    "WAR-008": "Advanced Robotics & Haptics"
}

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(message)s',
    handlers=[logging.FileHandler(LOG_FILE), logging.StreamHandler()]
)

def initialize_firebase():
    try:
        initialize_app()
        return firestore.client()
    except Exception:
        # If already initialized
        return firestore.client()

def provision_dynamic_timetable(db):
    """Wipes and provisions new randomized slots for today and tomorrow"""
    today = datetime.now()
    tomorrow = today + timedelta(days=1)
    
    days_to_provision = [today.strftime("%A"), tomorrow.strftime("%A")]
    
    logging.info(f"🧹 Clearing existing slots for {BOARD_ID} on {days_to_provision}")
    
    # Delete existing slots for this board on these days
    # for day in days_to_provision:
    #     slots = db.collection("timetable_slots")\
    #               .where(filter=FieldFilter("smart_board_id", "==", BOARD_ID))\
    #               .where(filter=FieldFilter("day_of_week", "==", day))\
    #               .stream()
    #     for slot in slots:
    #         slot.reference.delete()

    # Base timings (shifted slightly for 'dynamic' feel)
    base_starts = ["09:30", "10:30", "11:30", "13:00", "14:00", "15:00"]
    
    for day in days_to_provision:
        logging.info(f"📅 Provisioning {day}...")
        for i, base_start in enumerate(base_starts):
            # Add some randomness to start/end times (+/- 5-15 mins)
            try:
                start_dt = datetime.strptime(base_start, "%H:%M")
                shift = random.randint(-5, 15)
                actual_start = (start_dt + timedelta(minutes=shift)).strftime("%H:%M")
                actual_end = (start_dt + timedelta(minutes=shift + 50)).strftime("%H:%M")
                
                sub_id = random.choice(list(SUBJECT_POOL.keys()))
                
                slot_data = {
                    "smart_board_id": BOARD_ID,
                    "classroom_id": CLASSROOM_ID,
                    "day_of_week": day,
                    "period": i + 1,
                    "start_time": actual_start,
                    "end_time": actual_end,
                    "subject_id": sub_id,
                    "subject_name": SUBJECT_POOL[sub_id],
                    "faculty_emails": [FACULTY_EMAIL],
                    "section_id": SECTION_ID,
                    "is_active": True
                }
                db.collection("timetable_slots").add(slot_data)
                logging.info(f"  [Period {i+1}] {actual_start}-{actual_end}: {SUBJECT_POOL[sub_id]}")
            except Exception as e:
                logging.error(f"Error provisioning slot: {e}")

def update_active_session(db):
    """Simulates the board syncing the current metadata"""
    # Pick a random subject from the pool for the 'active' session simulation
    sub_id = random.choice(list(SUBJECT_POOL.keys()))
    course_display = SUBJECT_POOL[sub_id]

    logging.info(f"🔄 SYNCING ACTIVE SESSION: {course_display}")
    
    db.collection("ActiveSessions").document(CLASSROOM_ID).set({
        "course_name": course_display,
        "faculty_name": "Dr. Dynamic Wargame", 
        "faculty_id": FACULTY_ID,
        "faculty_email": FACULTY_EMAIL,
        "subject_id": sub_id,
        "section_id": SECTION_ID,
        "last_sync": firestore.SERVER_TIMESTAMP,
        "status": "active",
        "sessionId": CLASSROOM_ID,
        "smart_board_id": BOARD_ID
    }, merge=True)

def main():
    db = initialize_firebase()
    
    # Step 1: Provision the new dynamic data
    logging.info("🚀 STARTING DYNAMIC WARGAME PROVISIONING")
    provision_dynamic_timetable(db)
    
    # Step 2: Start the wargame loop
    start_time = datetime.now()
    end_time = start_time + timedelta(hours=WARGAME_DURATION_HRS)
    
    last_meta_update = 0
    
    logging.info(f"⚡ Entering simulation loop for {WARGAME_DURATION_HRS} hours...")
    try:
        while datetime.now() < end_time:
            now = time.time()
            # Update ActiveSession metadata every 5 minutes to simulate period changes/syncs
            if now - last_meta_update >= 300: 
                update_active_session(db)
                last_meta_update = now
            
            time.sleep(30)
    except KeyboardInterrupt:
        logging.info("Wargame stopped.")

if __name__ == "__main__":
    main()
