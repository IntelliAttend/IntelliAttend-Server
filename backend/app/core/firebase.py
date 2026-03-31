import logging
import os

import firebase_admin
from firebase_admin import credentials, auth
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
                # Search in priority:
                # 1. Current Working Directory
                # 2. Relative to this file's location (app/core/firebase.py)
                #    ../../../../config/ (project-level config)
                
                cwd = os.getcwd()
                file_dir = os.path.dirname(os.path.abspath(__file__))
                
                # Candidate 1: CWD
                candidate_1 = os.path.join(cwd, google_creds_path)
                # Candidate 2: Project Root Config (relative to this file: ../../../config/)
                candidate_2 = os.path.abspath(os.path.join(file_dir, "..", "..", "..", "config", google_creds_path))
                # Candidate 3: Backend Root (relative to this file: ../../)
                candidate_3 = os.path.abspath(os.path.join(file_dir, "..", "..", google_creds_path))
                
                if os.path.exists(candidate_1):
                    google_creds_path = candidate_1
                elif os.path.exists(candidate_2):
                    google_creds_path = candidate_2
                elif os.path.exists(candidate_3):
                    google_creds_path = candidate_3
                else:
                    # Fallback to CWD path for the warning message
                    google_creds_path = candidate_1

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
    pass

try:
    google_creds_path = (
        settings.GOOGLE_APPLICATION_CREDENTIALS
        or os.getenv("GOOGLE_APPLICATION_CREDENTIALS")
        or "serviceAccountKey.json"
    )

    if not os.path.isabs(google_creds_path):
        cwd = os.getcwd()
        file_dir = os.path.dirname(os.path.abspath(__file__))
        
        candidate_1 = os.path.join(cwd, google_creds_path)
        candidate_2 = os.path.abspath(os.path.join(file_dir, "..", "..", "..", "config", google_creds_path))
        candidate_3 = os.path.abspath(os.path.join(file_dir, "..", "..", google_creds_path))
        
        if os.path.exists(candidate_1):
            google_creds_path = candidate_1
        elif os.path.exists(candidate_2):
            google_creds_path = candidate_2
        elif os.path.exists(candidate_3):
            google_creds_path = candidate_3
        else:
            google_creds_path = candidate_1

    if os.path.exists(google_creds_path):
        db = AsyncClient.from_service_account_json(google_creds_path)
    else:
        db = AsyncClient()
except Exception as e:
    logger.error("Failed to initialize Firestore AsyncClient: %s", str(e))
    db = AsyncClient()


# Initialize Firebase Admin SDK
initialize_firebase()
