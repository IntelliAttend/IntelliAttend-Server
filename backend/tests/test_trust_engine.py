"""
Test Trust Engine - Verify points-based trust scoring
"""

import os
import sys

# Add backend to path
sys.path.append(os.path.join(os.getcwd(), "backend"))

# Mock Env Vars for Testing
os.environ["JWT_SECRET"] = "test_secret_key_for_unit_tests"
os.environ["DATABASE_URL"] = "sqlite:///:memory:"
os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = os.path.join(
    os.getcwd(), "intelliattend-a2564-firebase-adminsdk-fbsvc-7f2846438c.json"
)

import asyncio

import pytest

from app.services.trust_engine import TrustEngine


@pytest.mark.asyncio
async def test_trust_engine_scenarios():
    print("=" * 60)
    print("Testing Trust Engine (QR + GPS only)")
    print("=" * 60)

    expected_context = {
        "latitude": 17.5563,
        "longitude": 78.5616,
    }

    # Scenario 1: Perfect Presence (QR=50 + GPS=40 = 90)
    print("\n🟢 Scenario 1: Perfect Presence (Valid QR + Accurate GPS)")
    proximity_perfect = {
        "gps": {"latitude": 17.55631, "longitude": 78.56161, "accuracy": 10},
    }
    result = await TrustEngine.evaluate_trust(True, proximity_perfect, expected_context)
    print(f"   Score: {result['score']}/100 | Status: {result['status']}")
    assert result["score"] == 90  # QR(50) + GPS(40)
    assert result["status"] == "ACCEPT"

    # Scenario 2: Invalid QR, Valid GPS (Score 40 < FLAG 70 → REJECT)
    print("\n🔴 Scenario 2: Invalid QR, Valid GPS")
    proximity_no_qr = {
        "gps": {"latitude": 17.55631, "longitude": 78.56161, "accuracy": 10},
    }
    result = await TrustEngine.evaluate_trust(False, proximity_no_qr, expected_context)
    print(f"   Score: {result['score']}/100 | Status: {result['status']}")
    assert result["score"] == 40  # GPS only
    assert result["status"] == "REJECT"  # below FLAG 70 → REJECT

    # Scenario 3: Valid QR, No GPS (Score 50 < FLAG 70 → REJECT)
    print("\n🟡 Scenario 3: Valid QR, No GPS data")
    result = await TrustEngine.evaluate_trust(True, {}, expected_context)
    print(f"   Score: {result['score']}/100 | Status: {result['status']}")
    assert result["score"] == 50  # QR only
    assert result["status"] == "REJECT"  # QR alone without GPS is below FLAG 70

    # Scenario 4: Calibration Mode (always ACCEPT regardless of score)
    print("\n🟠 Scenario 4: Calibration Mode")
    context_calib = expected_context.copy()
    context_calib["calibration_mode"] = True
    proximity_weak = {
        "gps": {"latitude": 18.0, "longitude": 79.0, "accuracy": 100},
    }
    result = await TrustEngine.evaluate_trust(True, proximity_weak, context_calib)
    print(f"   Score: {result['score']}/100 | Status: {result['status']}")
    print(f"   Flags: {result['flags']}")
    assert result["status"] == "ACCEPT"
    assert "CALIBRATION_MODE" in result["flags"]

    print("\n✅ Trust Engine tests passed!")


if __name__ == "__main__":
    asyncio.run(test_trust_engine_scenarios())
