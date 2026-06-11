import firebase_admin
from firebase_admin import credentials, firestore
import os

# Try to find the service account key
key_path = 'backend/serviceAccountKey.json'
if not os.path.exists(key_path):
    print(f"Error: {key_path} not found")
    exit(1)

cred = credentials.Certificate(key_path)
if not firebase_admin._apps:
    firebase_admin.initialize_app(cred)
db = firestore.client()

# Check smart_boards collection
boards = db.collection('smart_boards').get()
print(f"--- Registered Smart Boards ({len(boards)}) ---")
for board in boards:
    data = board.to_dict()
    print(f"ID: {board.id} | Room: {data.get('room_name', 'N/A')} | Status: Registered")

# Check for CSE-45 specifically
print("\n--- Checking for CSE-45 ---")
docs = db.collection('smart_boards').where('room_name', '==', 'CSE-45').get()
if docs:
    for doc in docs:
        print(f"Found: {doc.id} -> {doc.to_dict()}")
else:
    # Try ID search
    doc = db.collection('smart_boards').document('CSE-45').get()
    if doc.exists:
        print(f"Found by ID: {doc.id} -> {doc.to_dict()}")
    else:
        print("Not found by room_name or ID 'CSE-45'")
