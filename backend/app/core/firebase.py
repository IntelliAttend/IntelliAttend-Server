import logging
import os

import firebase_admin
from firebase_admin import auth, credentials
from google.cloud.firestore import SERVER_TIMESTAMP, AsyncClient

from app.core.config import settings

logger = logging.getLogger(__name__)

# gRPC connection pool tuning — prevents connection queuing under burst traffic.
# Default gRPC pool size is 4; we increase it for concurrent Firestore operations.
os.environ.setdefault("GRPC_ARG_MAX_CONCURRENT_STREAMS", "100")
os.environ.setdefault("GRPC_ARG_KEEPALIVE_TIME_MS", "30000")
os.environ.setdefault("GRPC_ARG_KEEPALIVE_TIMEOUT_MS", "10000")
os.environ.setdefault("GRPC_ARG_KEEPALIVE_PERMIT_WITHOUT_CALLS", "1")


def initialize_firebase():
    """Initialize Firebase Admin SDK"""
    try:
        # Check if already initialized to avoid error on reload
        if not firebase_admin._apps:
            # Check for GOOGLE_APPLICATION_CREDENTIALS in settings or env
            google_creds_path = (
                settings.GOOGLE_APPLICATION_CREDENTIALS
                or os.getenv("GOOGLE_APPLICATION_CREDENTIALS")
            )

            # If no creds path provided, try to find a local default or use ADC
            if not google_creds_path:
                potential_key = "serviceAccountKey.json"
                # Search in priority: CWD, Backend Root, etc.
                if os.path.exists(potential_key):
                    google_creds_path = potential_key
                elif os.path.exists(os.path.join("backend", potential_key)):
                    google_creds_path = os.path.join("backend", potential_key)

            if google_creds_path and os.path.exists(google_creds_path):
                logger.info(f"Using service account from: {google_creds_path}")
                cred = credentials.Certificate(google_creds_path)
                firebase_admin.initialize_app(cred)
            else:
                # TITAN CORE: Default to IAM Service Account Identity (Zero-Key Deployment)
                logger.info("Using Cloud Run Default Service Account (ADC) for Firebase Auth")
                firebase_admin.initialize_app()

            logger.info("✅ Firebase Admin SDK initialized successfully")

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
    )

    if not google_creds_path:
        potential_key = "serviceAccountKey.json"
        if os.path.exists(potential_key):
            google_creds_path = potential_key
        elif os.path.exists(os.path.join("backend", potential_key)):
            google_creds_path = os.path.join("backend", potential_key)

    if google_creds_path and os.path.exists(google_creds_path):
        db = AsyncClient.from_service_account_json(google_creds_path)
    else:
        # Cloud Run IAM Role fallback
        db = AsyncClient()
except Exception as e:
    logger.error("Failed to initialize Firestore AsyncClient: %s", str(e))
    db = AsyncClient()


# Initialize Firebase Admin SDK
initialize_firebase()
