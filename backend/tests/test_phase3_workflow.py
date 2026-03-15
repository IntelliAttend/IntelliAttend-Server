from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from main import app

client = TestClient(app)

def test_root_health():
    """Baseline check that the API starts and responds"""
    response = client.get("/")
    assert response.status_code == 200
    assert response.json()["message"] == "IntelliAttend API is running"

if __name__ == "__main__":
    test_root_health()
