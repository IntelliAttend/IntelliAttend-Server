import logging
import os

import firebase_admin
from firebase_admin import auth, credentials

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
    """Initialize Firebase Admin SDK (Auth only — no Firestore)."""
    try:
        if not firebase_admin._apps:
            creds_path = _resolve_credentials_path()
            # The project comes ONLY from configuration (validated in config.py).
            # Never fall back to a production project — a missing value must
            # fail loudly rather than silently attaching dev code to prod.
            project_id = settings.FIREBASE_PROJECT_ID

            if creds_path:
                logger.info("Using service account from: %s", creds_path)
                cred = credentials.Certificate(creds_path)
                firebase_admin.initialize_app(cred, {"projectId": project_id})
            else:
                logger.warning("Service account file not found. Using Application Default.")
                options = {"projectId": project_id}
                service_account_id = os.getenv("FIREBASE_SERVICE_ACCOUNT")
                if service_account_id:
                    options["serviceAccountId"] = service_account_id
                firebase_admin.initialize_app(options=options)

            logger.info("Firebase Admin SDK initialized successfully (Auth only — no Firestore)")
    except Exception as e:
        logger.error("Failed to initialize Firebase: %s", str(e))
        raise


initialize_firebase()
