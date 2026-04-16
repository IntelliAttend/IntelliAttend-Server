import asyncio
import os
import sys
from unittest.mock import AsyncMock, MagicMock

# Add project root to path
sys.path.append(os.getcwd())

# Mock firebase before importing app components
mock_db = MagicMock()
sys.modules["app.core.firebase"] = MagicMock(db=mock_db)

from app.services.play_integrity_service import PlayIntegrityService
from app.services.trust_engine import TrustEngine


async def run_integrity_simulation():
    print("🛡️ Starting Play Integrity & Trust Engine Integration Simulation...")
    print("=" * 70)

    # Mock LocationValidationService.validate_location_hierarchically
    from app.services.location_validation_service import LocationValidationService

    LocationValidationService.validate_location_hierarchically = AsyncMock(
        return_value={
            "valid": True,
            "flags": [],
            "layers": {
                "campus": {"valid": True, "distance_from_center": 10},
                "wifi": {"valid": True},
                "ble": {"valid": True, "matched_beacons": ["beacon_1"]},
            },
        }
    )

    # Mock context for TrustEngine
    expected_context = {
        "room_id": "room_123",
        "latitude": 12.9716,
        "longitude": 77.5946,
        "calibration_mode": False,
    }

    # Mock proximity data (perfect signals for testing integrity override)
    proximity_data = {
        "gps": {"latitude": 12.9716, "longitude": 77.5946, "accuracy": 10},
        "wifi": {"bssid": "AA:BB:CC:DD:EE:FF"},
        "ble": [{"uuid": "beacon_1", "rssi": -50}],
    }

    # --- SCENARIO 1: SUCCESSFUL VALIDATION ---
    print("\n--- SCENARIO 1: Successful Integrity Validation ---")
    verdict = await PlayIntegrityService.validate_integrity_token(
        token="mock_integrity_token",
        expected_nonce="nonce_123",
        student_id="student_1",
        session_id="session_1",
    )
    print(f"Integrity Verdict: {verdict['reason']} (Valid: {verdict['valid']})")

    trust = await TrustEngine.evaluate_trust(
        qr_valid=True,
        proximity_data=proximity_data,
        expected_context=expected_context,
        integrity_verdict=verdict,
    )
    print(f"Trust Score: {trust['score']}, Status: {trust['status']}")
    assert trust["status"] == "ACCEPT"

    # --- SCENARIO 2: FAILED INTEGRITY (ROOTED / PRODUCTION POLICY) ---
    print("\n--- SCENARIO 2: Rooted Device (Production Mode Policy) ---")
    # Simulate a failed verdict that should block
    failed_verdict = {
        "valid": False,
        "verdict": "MEETS_BASIC_INTEGRITY",
        "nonce_match": True,
        "device_integrity": False,
        "is_rooted": True,
        "should_block": True,
        "reason": "Device security failure: Rooted",
    }

    trust = await TrustEngine.evaluate_trust(
        qr_valid=True,
        proximity_data=proximity_data,
        expected_context=expected_context,
        integrity_verdict=failed_verdict,
    )
    print(f"Integrity Verdict: {failed_verdict['reason']}")
    print(f"Trust Score: {trust['score']}, Status: {trust['status']} (EXPECTED: REJECT)")
    assert trust["status"] == "REJECT"

    # --- SCENARIO 3: FAIL-OPEN (API DOWN) ---
    print("\n--- SCENARIO 3: Integrity API Error (Fail-Open) ---")
    error_verdict = {
        "valid": False,
        "verdict": "API_ERROR",
        "nonce_match": True,
        "device_integrity": True,
        "is_rooted": False,
        "should_block": False,
        "reason": "Integrity service error: 503 Service Unavailable",
    }

    trust = await TrustEngine.evaluate_trust(
        qr_valid=True,
        proximity_data=proximity_data,
        expected_context=expected_context,
        integrity_verdict=error_verdict,
    )
    print(f"Integrity Verdict: {error_verdict['reason']}")
    print(f"Trust Score: {trust['score']}, Status: {trust['status']} (EXPECTED: ACCEPT with flag)")
    assert trust["status"] == "ACCEPT"
    assert (
        "FAIL_INTEGRITY_CHECK" not in trust["flags"]
    )  # Since we failed-open with device_integrity=True

    # --- SCENARIO 4: CONTEXTUAL ALLOW (ROOTED IN DEV) ---
    print("\n--- SCENARIO 4: Contextual Allow (Rooted in Development) ---")
    dev_verdict = {
        "valid": False,
        "verdict": "MEETS_BASIC_INTEGRITY",
        "nonce_match": True,
        "device_integrity": False,
        "is_rooted": True,
        "should_block": False,  # Policy: CONTEXTUAL + ENV: development
        "reason": "Device security failure: Rooted",
    }

    trust = await TrustEngine.evaluate_trust(
        qr_valid=True,
        proximity_data=proximity_data,
        expected_context=expected_context,
        integrity_verdict=dev_verdict,
    )
    print(f"Integrity Verdict: {dev_verdict['reason']}")
    print(f"Trust Score: {trust['score']}, Status: {trust['status']} (EXPECTED: ACCEPT with flags)")
    assert trust["status"] == "ACCEPT"
    assert "DEVICE_ROOTED" in trust["flags"]

    print("\n✨ Integrity Simulation Complete! All logic gates verified.")


if __name__ == "__main__":
    asyncio.run(run_integrity_simulation())
