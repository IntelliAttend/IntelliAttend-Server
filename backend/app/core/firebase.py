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


class _EmulatorCredential(credentials.Base):
    """A credential that reaches nothing.

    The Auth emulator verifies its own tokens, so the SDK never needs a
    Google credential. But ``initialize_app`` resolves one anyway when it
    is not given any, and on a developer machine that resolution fails
    with "Your default credentials were not found" - before the emulator
    path is ever reached.

    This stands in for it. The SDK replaces it with its own fake
    credential for the emulator, so this is only here to satisfy the
    initialisation.
    """

    def __init__(self, project_id: str) -> None:
        super().__init__()
        self._project_id = project_id

    def get_credential(self):
        return None

    @property
    def project_id(self) -> str:
        return self._project_id


def initialize_firebase():
    """Initialize Firebase Admin SDK (Auth only — no Firestore)."""
    try:
        if not firebase_admin._apps:
            creds_path = _resolve_credentials_path()
            project_id = settings.FIREBASE_PROJECT_ID or os.getenv(
                "GOOGLE_CLOUD_PROJECT", "intelliattend-a2564"
            )

            emulator_host = os.getenv("FIREBASE_AUTH_EMULATOR_HOST")
            if emulator_host:
                # The Auth emulator signs and verifies its own tokens, and
                # asks for no Google credentials. Asking for them anyway
                # fails with "Your default credentials were not found", so
                # the app is initialised with a credential that reaches
                # nothing and the SDK's emulator path takes over.
                logger.info("Using the Firebase Auth emulator at %s", emulator_host)
                firebase_admin.initialize_app(
                    _EmulatorCredential(project_id),
                    {"projectId": project_id},
                )
            elif creds_path:
                logger.info("Using service account from: %s", creds_path)
                cred = credentials.Certificate(creds_path)
                firebase_admin.initialize_app(cred, {"projectId": project_id})
            else:
                logger.warning("Service account file not found. Using Application Default.")
                service_account_id = os.getenv(
                    "FIREBASE_SERVICE_ACCOUNT",
                    "firebase-adminsdk-fbsvc@intelliattend-a2564.iam.gserviceaccount.com",
                )
                firebase_admin.initialize_app(
                    options={"serviceAccountId": service_account_id, "projectId": project_id}
                )

            logger.info("Firebase Admin SDK initialized successfully (Auth only — no Firestore)")
    except Exception as e:
        logger.error("Failed to initialize Firebase: %s", str(e))
        raise


initialize_firebase()
