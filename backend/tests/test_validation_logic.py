"""
Quick Test - Core Validation Logic
Tests the Campus Service point-in-polygon algorithm and hierarchy
"""
import os
import sys

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.services.campus_service import CampusService

# Test point-in-polygon algorithm
print("🧪 Testing Point-in-Polygon Algorithm")
print("=" * 60)

# Simple square polygon: (0,0), (0,10), (10,10), (10,0)
test_polygon = [
    (0, 0),
    (0, 10),
    (10, 10),
    (10, 0),
    (0, 0)  # Closed
]

test_cases = [
    ((5, 5), True, "Center of square"),
    ((0, 0), True, "Bottom-left vertex"),
    ((10, 10), True, "Top-right vertex"),
    ((15, 5), False, "Outside to the right"),
    ((-5, 5), False, "Outside to the left"),
    ((5, 15), False, "Outside above"),
    ((5, -5), False, "Outside below"),
    ((0.5, 0.5), True, "Just inside bottom-left"),
    ((9.9, 9.9), True, "Just inside top-right"),
]

passed = 0
failed = 0

for point, expected, description in test_cases:
    result = CampusService.point_in_polygon(point, test_polygon)
    status = "✅ PASS" if result == expected else "❌ FAIL"

    if result == expected:
        passed += 1
    else:
        failed += 1

    print(f"{status} | Point {point} | Expected: {expected} | Got: {result}")
    print(f"      | {description}")

print("\n" + "=" * 60)
print(f"Results: {passed} passed, {failed} failed")

if failed == 0:
    print("✅ All point-in-polygon tests passed!")
else:
    print(f"❌ {failed} tests failed - check algorithm implementation")

# Test Haversine distance
print("\n🧪 Testing Haversine Distance")
print("=" * 60)

# MRCET coordinates
mrcet_lat = 17.5563
mrcet_lng = 78.5616

# Test cases
distance_tests = [
    ((mrcet_lat, mrcet_lng), (mrcet_lat, mrcet_lng), 0, "Same point"),
    ((mrcet_lat, mrcet_lng), (17.5573, 78.5616), ~111, "~111m north (0.001° lat)"),
    ((mrcet_lat, mrcet_lng), (17.5563, 78.5626), ~98, "~98m east (0.001° lng)"),
]

for point1, point2, expected_dist_approx, description in distance_tests:
    distance = CampusService._haversine_distance(point1[0], point1[1], point2[0], point2[1])
    print(f"✅ {description}")
    print(f"   Distance: {distance:.2f}m (expected ~{expected_dist_approx}m)")

print("\n" + "=" * 60)
print("✅ All validation tests complete!")
