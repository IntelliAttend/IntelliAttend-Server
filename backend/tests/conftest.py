import os

# Mock Environment Variables for all tests
os.environ['JWT_SECRET'] = 'test_secret_key_for_unit_tests'
os.environ['DATABASE_URL'] = 'sqlite:///:memory:'
os.environ['FIREBASE_PROJECT_ID'] = 'intelliattend-a2564'
# Path to service account (use relative to project root or mock it)
os.environ['GOOGLE_APPLICATION_CREDENTIALS'] = os.path.join(os.getcwd(), 'intelliattend-a2564-firebase-adminsdk-fbsvc-7f2846438c.json')

import pytest

from app.core.observability import shutdown_observability


@pytest.fixture(scope="session", autouse=True)
def cleanup_observability():
    """Ensure observability is shut down after the test session"""
    yield
    shutdown_observability()
