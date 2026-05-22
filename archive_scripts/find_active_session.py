import os
import asyncio
from firebase_admin import firestore, initialize_app, credentials
from dotenv import load_dotenv

# Load credentials from backend/.env
env_path = os.path.join("backend", ".env")
load_dotenv(dotenv_path=env_path)

# Adjust path if relative
creds_path = os.getenv("GOOGLE_APPLICATION_CREDENTIALS")
if creds_path and not os.path.isabs(creds_path):
    os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = os.path.join("backend", creds_path)

def initialize_firebase():
    try:
        initialize_app()
        return firestore.client()
    except Exception as e:
        print(f"Firebase Init Failed: {e}")
        exit(1)

def find_session():
    db = initialize_firebase()
    print("Searching for active sessions in room_4208...")
    
    # 1. Check if "room_4208" doc exists (even if it's not the session_id)
    doc = db.collection("ActiveSessions").document("room_4208").get()
    if doc.exists:
        print(f"Found document with ID 'room_4208': {doc.to_dict()}")
    else:
        print("No document with ID 'room_4208' found.")

    # 2. Query for documents where classroom_id == "room_4208"
    query = db.collection("ActiveSessions").where("classroom_id", "==", "room_4208").where("status", "==", "active").limit(5).get()
    
    if not query:
        print("No active sessions found for classroom_id 'room_4208'.")
    else:
        for d in query:
            print(f"Found Active Session: ID={d.id} Data={d.to_dict()}")

    # 3. Check for faculty fac03
    print("\nSearching for active sessions for fac03...")
    query_fac = db.collection("ActiveSessions").where("faculty_id", "==", "FAC03").where("status", "==", "active").limit(5).get()
    for d in query_fac:
        print(f"Found Faculty Session: ID={d.id} Data={d.to_dict()}")

if __name__ == "__main__":
    find_session()
