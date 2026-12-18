import logging
import os

import firebase_admin
from firebase_admin import auth, credentials

from app.core.config import assert_emulator_allowed, settings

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
    # Defence in depth: never let the unsigned-token emulator into production.
    assert_emulator_allowed()
    try:
        if not firebase_admin._apps:
            creds_path = _resolve_credentials_path()
            # The project comes ONLY from configuration (validated in config.py).
            # Never fall back to a production project — a missing value must
            # fail loudly rather than silently attaching dev code to prod.
            project_id = settings.FIREBASE_PROJECT_ID

            emulator_host = (
                settings.FIREBASE_AUTH_EMULATOR_HOST
                or os.getenv("FIREBASE_AUTH_EMULATOR_HOST")
            )
            if emulator_host:
                # The Auth emulator signs and verifies its own tokens, and
                # asks for no Google credentials. Asking for them anyway
                # fails with "Your default credentials were not found", so
                # the app is initialised with a credential that reaches
                # nothing and the SDK's emulator path takes over.
                #
                # The SDK detects the emulator by reading this variable from
                # os.environ, so a value coming from .env (via pydantic) must
                # be exported here too — otherwise tokens are verified against
                # the real Firebase project and fail with "no kid claim".
                os.environ.setdefault("FIREBASE_AUTH_EMULATOR_HOST", emulator_host)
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
                logger.info("No service account file found - using project-id-only credential for token verification.")
                firebase_admin.initialize_app(
                    _EmulatorCredential(project_id),
                    {"projectId": project_id},
                )

            logger.info("Firebase Admin SDK initialized successfully (Auth only — no Firestore)")
    except Exception as e:
        logger.error("Failed to initialize Firebase: %s", str(e))
        raise


initialize_firebase()
