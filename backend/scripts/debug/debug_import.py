import os
import sys

# Setup path
sys.path.append(os.path.join(os.getcwd(), "backend"))

# Setup Environment
os.environ["DATABASE_URL"] = "sqlite:///:memory:"
os.environ["JWT_SECRET"] = "test"
os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = os.path.join(
    os.getcwd(), "intelliattend-a2564-firebase-adminsdk-fbsvc-7f2846438c.json"
)

try:
    print("Attempting to import app.services.auth_service...")
    print("Import successful!")
except Exception as e:
    print(f"Import failed: {e}")
    import traceback

    traceback.print_exc()

try:
    print("Attempting to import backend.tests.unit.test_firebase_auth...")
    print("Test module import successful!")
except Exception as e:
    print(f"Test module import failed: {e}")
    import traceback

    traceback.print_exc()
