#!/usr/bin/env python3
"""
Script to query Firestore for student 23N31A6645 and return firebase_uid and device info
"""
import sys
import os

# Add the backend directory to the path so we can import the app modules
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from google.cloud.firestore import Client
from firebase_admin import credentials, initialize_app

# Path to the service account key
SERVICE_ACCOUNT_PATH = "/Users/balaseetharamanjaneyulu/Dev/IntelliAttend /IntelliAttend-Server/config/serviceAccountKey.json"

# Initialize Firebase Admin SDK
cred = credentials.Certificate(SERVICE_ACCOUNT_PATH)
initialize_app(cred)

# Initialize Firestore client
db = Client.from_service_account_json(SERVICE_ACCOUNT_PATH)

# Query the user document
student_id = "23N31A6645"
doc_ref = db.collection("users").document(student_id)
doc = doc_ref.get()

if doc.exists:
    data = doc.to_dict()
    print(f"Student ID: {student_id}")
    print(f"firebase_uid: {data.get('firebase_uid', 'N/A')}")
    print(f"email: {data.get('email', 'N/A')}")
    print(f"device_id: {data.get('device_id', 'N/A')}")
    print(f"device_fingerprint: {data.get('device_fingerprint', 'N/A')}")
    print(f"status: {data.get('status', 'N/A')}")
    print("\nAll fields:")
    for key, value in data.items():
        print(f"  {key}: {value}")
else:
    print(f"Document {student_id} not found in users collection")
