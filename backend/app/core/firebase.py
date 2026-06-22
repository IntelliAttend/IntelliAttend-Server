import logging
import os

import firebase_admin
from firebase_admin import auth, credentials, firestore

from app.core.config import settings

logger = logging.getLogger(__name__)


def _resolve_credentials_path() -> str | None:
    raw_path = (
        settings.GOOGLE_APPLICATION_CREDENTIALS
        or os.getenv("GOOGLE_APPLICATION_CREDENTIALS")
        or "serviceAccountKey.json"
    )

    if os.path.isabs(raw_path):
        return raw_path if os.path.exists(raw_path) else None

    cwd = os.getcwd()
    file_dir = os.path.dirname(os.path.abspath(__file__))

    candidates = [
        os.path.join(cwd, raw_path),
        os.path.abspath(os.path.join(file_dir, "..", "..", "..", "config", raw_path)),
        os.path.abspath(os.path.join(file_dir, "..", "..", raw_path)),
    ]

    for candidate in candidates:
        if os.path.exists(candidate):
            return candidate

    return None


def initialize_firebase():
    """Initialize Firebase Admin SDK (Auth only)."""
    try:
        if not firebase_admin._apps:
            creds_path = _resolve_credentials_path()

            if creds_path:
                logger.info("Using service account from: %s", creds_path)
                cred = credentials.Certificate(creds_path)
                firebase_admin.initialize_app(cred)
            else:
                logger.warning("Service account file not found. Using Application Default.")
                service_account_id = os.getenv(
                    "FIREBASE_SERVICE_ACCOUNT",
                    "firebase-adminsdk-fbsvc@intelliattend-a2564.iam.gserviceaccount.com",
                )
                firebase_admin.initialize_app(options={"serviceAccountId": service_account_id})

            logger.info("Firebase Admin SDK initialized successfully")
    except Exception as e:
        logger.error("Failed to initialize Firebase: %s", str(e))


initialize_firebase()


try:
    db = firestore.client()
except Exception:
    db = None
