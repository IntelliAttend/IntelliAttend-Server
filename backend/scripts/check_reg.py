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

# Check smart_boards collection
print(f"--- Registered Smart Boards ({len(boards)}) ---")
for board in boards:
    data = board.to_dict()

# Check for CSE-45 specifically
print("\n--- Checking for CSE-45 ---")
if docs:
    for doc in docs:
        print(f"Found: {doc.id} -> {doc.to_dict()}")
else:
    # Try ID search
    if doc.exists:
        print(f"Found by ID: {doc.id} -> {doc.to_dict()}")
    else:
        print("Not found by room_name or ID 'CSE-45'")
