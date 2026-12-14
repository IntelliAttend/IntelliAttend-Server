"""Mint a short-lived Firebase custom token for an existing staging user.

Runs inside the API container, which already has the staging Firebase
service account via GOOGLE_APPLICATION_CREDENTIALS. Read-only: no data changes.
"""
import sys

import firebase_admin
from firebase_admin import auth

firebase_admin.initialize_app()
email = sys.argv[1]
user = auth.get_user_by_email(email)
print(auth.create_custom_token(user.uid).decode())
