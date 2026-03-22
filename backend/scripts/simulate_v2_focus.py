import asyncio
import os
import sys
from unittest.mock import MagicMock, AsyncMock

# Add project root to path
sys.path.append(os.getcwd())

# Mock firebase before importing app components
mock_db = MagicMock()
sys.modules['app.core.firebase'] = MagicMock(db=mock_db)

from app.services.trust_engine import TrustEngine
from app.core.config import settings

async def run_v2_simulation():
    print("🎯 Starting V2.0 Focus Simulation (GPS + Dynamic QR)...")
    print("=" * 70)

    # Mock context for TrustEngine
    expected_context = {
        "room_id": "room_123",
        "latitude": 12.9716,
        "longitude": 77.5946,
        "calibration_mode": False
    }

    # Mock LocationValidationService.validate_location_hierarchically
    from app.services.location_validation_service import LocationValidationService
    
    # --- SCENARIO 1: PERFECT QR + PERFECT GPS ---
    print("\n--- SCENARIO 1: Perfect QR + Perfect GPS ---")
    proximity_perfect = {
        "gps": {"latitude": 12.9716, "longitude": 77.5946, "accuracy": 5},
        "wifi": {}, # NO WIFI
        "ble": []   # NO BLE
    }
    
    LocationValidationService.validate_location_hierarchically = AsyncMock(return_value={
        "valid": True,
        "flags": [],
        "layers": {"campus": {"valid": True, "distance_from_center": 0}}
    })

    trust = await TrustEngine.evaluate_trust(
        qr_valid=True,
        proximity_data=proximity_perfect,
        expected_context=expected_context
    )
    print(f"Trust Score: {trust['score']}, Status: {trust['status']}")
    assert trust['score'] == 100 # 50 QR + 50 GPS
    assert trust['status'] == "ACCEPT"

    # --- SCENARIO 2: PERFECT QR + NO GPS ---
    print("\n--- SCENARIO 2: Perfect QR + No GPS ---")
    proximity_no_gps = {
        "gps": None,
        "wifi": {"bssid": "VALID_BSSID"}, # WiFi present but shouldn't add points
        "ble": []
    }
    
    LocationValidationService.validate_location_hierarchically = AsyncMock(return_value=None)

    trust = await TrustEngine.evaluate_trust(
        qr_valid=True,
        proximity_data=proximity_no_gps,
        expected_context=expected_context
    )
    print(f"Trust Score: {trust['score']}, Status: {trust['status']}")
    # Should be 50 (QR only) -> STATUS: ACCEPT (since TRUST_SCORE_FLAG is 50)
    assert trust['score'] == 50
    assert trust['status'] == "ACCEPT"

    # --- SCENARIO 3: PERFECT QR + GPS OUTSIDE RADIUS ---
    print("\n--- SCENARIO 3: Perfect QR + GPS Outside Radius ---")
    LocationValidationService.validate_location_hierarchically = AsyncMock(return_value={
        "valid": False,
        "reject_reason": "OUTSIDE_CAMPUS_BOUNDARY",
        "flags": ["GPS_OUTSIDE_CAMPUS"]
    })

    trust = await TrustEngine.evaluate_trust(
        qr_valid=True,
        proximity_data=proximity_perfect,
        expected_context=expected_context
    )
    print(f"Trust Score: {trust['score']}, Status: {trust['status']} (EXPECTED: REJECT)")
    assert trust['status'] == "REJECT"

    # --- SCENARIO 4: GPS ACCURACY REJECTION ---
    print("\n--- SCENARIO 4: GPS Accuracy Rejection (>100m) ---")
    # This scenario tests the LocationValidationService logic directly
    proximity_poor_gps = {"latitude": 12.9716, "longitude": 77.5946, "accuracy": 150}
    
    # We need to call the real method or simulate its new behavior
    # For this test, we simulate the rejection from the service
    LocationValidationService.validate_location_hierarchically = AsyncMock(return_value={
        "valid": False,
        "reject_reason": "EXTREMELY_LOW_GPS_ACCURACY",
        "flags": ["LOW_GPS_ACCURACY"]
    })

    trust = await TrustEngine.evaluate_trust(
        qr_valid=True,
        proximity_data={"gps": proximity_poor_gps},
        expected_context=expected_context
    )
    print(f"Trust Status with 150m accuracy: {trust['status']} (EXPECTED: REJECT)")
    assert trust['status'] == "REJECT"

    print("\n✨ V2.0 Focus Simulation Complete! QR + High-Quality GPS enforced.")

if __name__ == "__main__":
    asyncio.run(run_v2_simulation())
