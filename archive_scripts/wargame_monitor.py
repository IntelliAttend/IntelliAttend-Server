import os
import time
import subprocess
import itertools
import logging
from datetime import datetime, timedelta
import psutil
from firebase_admin import firestore, initialize_app, credentials

# --- CONFIGURATION ---
EXE_PATH = r"build\windows\x64\runner\Debug\intelliattend_smartboard.exe"
SESSION_ID = "poc-test-001"
INJECTION_INTERVAL_SEC = 180  # 3 minutes
MONITOR_INTERVAL_SEC = 10     # 10 seconds
LOG_INTERVAL_SEC = 60         # 1 minute
WARGAME_DURATION_HRS = 24
LOG_FILE = "wargame_results.log"

# Setup logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(message)s',
    handlers=[
        logging.FileHandler(LOG_FILE),
        logging.StreamHandler()
    ]
)

def initialize_firebase():
    try:
        # Assumes GOOGLE_APPLICATION_CREDENTIALS env var is set or default auth exists
        initialize_app()
        return firestore.client()
    except Exception as e:
        logging.error(f"Failed to initialize Firebase: {e}")
        exit(1)

def launch_smartboard():
    logging.info(f"Launching SmartBoard binary: {EXE_PATH}")
    try:
        # Use POPEN to run in background without blocking
        process = subprocess.Popen(
            [EXE_PATH],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            creationflags=subprocess.CREATE_NEW_CONSOLE if os.name == 'nt' else 0
        )
        return process
    except Exception as e:
        logging.error(f"Failed to launch SmartBoard: {e}")
        return None

def setup_session_document(db):
    logging.info(f"Ensuring session document {SESSION_ID} exists...")
    doc_ref = db.collection("ActiveSessions").document(SESSION_ID)
    doc = doc_ref.get()
    if not doc.exists:
        doc_ref.set({
            "sessionId": SESSION_ID,
            "smart_board_id": "POC-DEVICE-001",
            "status": "active",
            "course_name": "PoC 24h Wargame",
            "faculty_name": "Architect Bot",
            "created_at": firestore.SERVER_TIMESTAMP
        })
        logging.info(f"Created session document {SESSION_ID}")
    else:
        logging.info(f"Session document {SESSION_ID} already exists.")

def run_wargame():
    db = initialize_firebase()
    setup_session_document(db)
    start_time = datetime.now()
    end_time = start_time + timedelta(hours=WARGAME_DURATION_HRS)
    
    logging.info(f"Wargame started at {start_time}")
    logging.info(f"Target end time: {end_time}")

    smartboard_proc = launch_smartboard()
    if not smartboard_proc:
        return

    last_injection_time = 0
    last_log_time = 0
    attendee_counter = itertools.count(1)

    try:
        while datetime.now() < end_time:
            current_time = time.time()
            
            # 1. Check Process Health
            if smartboard_proc.poll() is not None:
                exit_code = smartboard_proc.returncode
                stdout, stderr = smartboard_proc.communicate()
                logging.error(f"CRITICAL: SmartBoard process exited unexpectedly at {datetime.now()}")
                logging.error(f"Exit Code: {exit_code}")
                logging.error(f"Last Stderr: {stderr}")
                break

            # 2. Inject Attendee (Every 3 mins)
            if current_time - last_injection_time >= INJECTION_INTERVAL_SEC:
                try:
                    idx = next(attendee_counter)
                    stu_id = f"STU{idx:03d}"
                    db.collection("ActiveSessions").document(SESSION_ID)\
                      .collection("attendees").add({
                          "student_id": stu_id,
                          "timestamp": firestore.SERVER_TIMESTAMP
                      })
                    logging.info(f"Injected {stu_id} into {SESSION_ID}")
                    last_injection_time = current_time
                except Exception as e:
                    logging.error(f"Injection failed: {e}")

            # 3. Log Status (Every 1 min)
            if current_time - last_log_time >= LOG_INTERVAL_SEC:
                uptime = datetime.now() - start_time
                logging.info(f"Status Check: Uptime {uptime} | Process PID: {smartboard_proc.pid}")
                last_log_time = current_time

            time.sleep(MONITOR_INTERVAL_SEC)

        if datetime.now() >= end_time:
            logging.info("WARGAME COMPLETE: 24 hours reached successfully.")
            
    except KeyboardInterrupt:
        logging.info("Wargame interrupted by user.")
    finally:
        if smartboard_proc and smartboard_proc.poll() is None:
            logging.info("Terminating SmartBoard process...")
            smartboard_proc.terminate()

if __name__ == "__main__":
    run_wargame()
