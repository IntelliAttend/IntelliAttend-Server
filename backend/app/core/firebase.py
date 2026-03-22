import logging
import os

import firebase_admin
from firebase_admin import credentials
from google.cloud.firestore import AsyncClient, SERVER_TIMESTAMP

from app.core.config import settings

logger = logging.getLogger(__name__)


def initialize_firebase():
    """Initialize Firebase Admin SDK"""
    try:
        # Check if already initialized to avoid error on reload
        if not firebase_admin._apps:
            # Check for GOOGLE_APPLICATION_CREDENTIALS in settings or env
            google_creds_path = (
                settings.GOOGLE_APPLICATION_CREDENTIALS
                or os.getenv("GOOGLE_APPLICATION_CREDENTIALS")
                or "serviceAccountKey.json"
            )

            # Absolute path check
            if not os.path.isabs(google_creds_path):
                # Try relative to current file or backend root
                backend_root = os.getcwd()
                google_creds_path = os.path.join(backend_root, google_creds_path)

            if os.path.exists(google_creds_path):
                logger.info(f"Using service account from: {google_creds_path}")
                cred = credentials.Certificate(google_creds_path)
                firebase_admin.initialize_app(cred)
            else:
                logger.warning(
                    f"Warning: {google_creds_path} not found. Using Application Default."
                )
                firebase_admin.initialize_app()

            logger.info("Firebase Admin SDK initialized successfully")

    except Exception as e:
        logger.error("Failed to initialize Firebase: %s", str(e))


# Global Firestore client instance (Async)
try:
    from google.cloud.firestore import SERVER_TIMESTAMP
except ImportError:
    # Some older versions or specific setups might need a different import path
    from google.cloud.firestore_v1 import SERVER_TIMESTAMP

try:
    google_creds_path = (
        settings.GOOGLE_APPLICATION_CREDENTIALS
        or os.getenv("GOOGLE_APPLICATION_CREDENTIALS")
        or "serviceAccountKey.json"
    )

    if not os.path.isabs(google_creds_path):
        backend_root = os.getcwd()
        google_creds_path = os.path.join(backend_root, google_creds_path)

    if os.path.exists(google_creds_path):
        db = AsyncClient.from_service_account_json(google_creds_path)
    else:
        db = AsyncClient()
except Exception as e:
    logger.error("Failed to initialize Firestore AsyncClient: %s", str(e))
    db = AsyncClient()


# Initialize Firebase Admin SDK
initialize_firebase()
