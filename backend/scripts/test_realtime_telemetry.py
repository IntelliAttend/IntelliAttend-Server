import asyncio
import json
from unittest.mock import MagicMock, AsyncMock
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())

async def test_telemetry_flow():
    print("📡 Starting Real-Time Telemetry Flow Verification...")
    print("=" * 70)

    # 1. Setup Mocks
    from app.services.websocket_manager import manager
    from app.services.telemetry_service import telemetry
    
    # Mock Websockets
    mock_faculty_ws = AsyncMock()
    mock_admin_ws = AsyncMock()
    
    # 2. Simulate Connections
    print("1. Simulating WebSocket Handshakes...")
    # Faculty joins session room
    await manager.connect(mock_faculty_ws, room_id="session_CS101")
    # Admin joins global heatmap channel
    await manager.connect(mock_admin_ws, global_channel="admin_heatmap")
    
    print(f"   Active Rooms: {list(manager.rooms.keys())}")
    print(f"   Admin Subscribers: {len(manager.global_channels['admin_heatmap'])}")

    # 3. Simulate Student Join Events
    print("\n2. Simulating 3 Student Joins in Science Block...")
    students = [
        ("STU_001", "Alice"),
        ("STU_002", "Bob"),
        ("STU_003", "Charlie")
    ]
    
    for stu_id, name in students:
        print(f"   Processing scan for {name}...")
        await telemetry.publish_attendance_event(
            session_id="CS101",
            student_id=stu_id,
            student_name=name,
            classroom_id="4114" # Mapped to Science Block
        )
    
    # 4. Verify Faculty Broadcasts
    print("\n3. Verifying Faculty Telemetry (Instant)...")
    # Should have called send_text for each student
    assert mock_faculty_ws.send_text.call_count == 3
    last_faculty_msg = json.loads(mock_faculty_ws.send_text.call_args[0][0])
    print(f"   Last Faculty Event: {last_faculty_msg['event_type']} - Total: {last_faculty_msg['session_total']}")
    assert last_faculty_msg["session_total"] == 3
    print("   ✅ Faculty received instant micro-telemetry.")

    # 5. Verify Admin Aggregation
    print("\n4. Verifying Admin Heatmap (Aggregated)...")
    # We manually trigger one throttled broadcast for testing
    await telemetry.throttled_admin_broadcast_once() # Internal helper for test
    
    assert mock_admin_ws.send_text.call_count == 1
    admin_msg = json.loads(mock_admin_ws.send_text.call_args[0][0])
    print(f"   Global Students: {admin_msg['total_verified']}")
    print(f"   Active Sessions: {admin_msg['active_sessions']}")
    
    # Find Science Block zone
    science_zone = next(z for z in admin_msg["zones"] if z["zone_name"] == "Science Block")
    print(f"   Science Block Occupancy: {science_zone['current_occupancy']}")
    
    assert admin_msg["total_verified"] == 3
    assert science_zone["current_occupancy"] == 3
    print("   ✅ Admin received aggregated macro-telemetry.")

    # 6. Verify Heartbeat/Pruning
    print("\n5. Testing Connection Resilience (Pruning)...")
    # Simulate a failure on faculty WS
    mock_faculty_ws.send_json.side_effect = Exception("Connection Lost")
    await manager.heartbeat_once() # Internal helper for test
    
    assert "session_CS101" not in manager.rooms
    print("   ✅ Dead 'ghost' connection pruned successfully.")

    print("\n✨ Real-Time Telemetry Module Verified!")

# Add helper methods to classes for testing without infinite loops
from app.services.telemetry_service import TelemetryService
async def throttled_admin_broadcast_once(self):
    zones_payload = []
    for name, count in self.zone_occupancy.items():
        zones_payload.append({"zone_name": name, "current_occupancy": count, "max_capacity": 1000})
    heatmap_update = {
        "event_type": "CAMPUS_HEATMAP_UPDATE",
        "total_verified": self.total_verified_students,
        "active_sessions": 1, # Mock
        "zones": zones_payload
    }
    from app.services.websocket_manager import manager
    await manager.broadcast_to_global("admin_heatmap", heatmap_update)

TelemetryService.throttled_admin_broadcast_once = throttled_admin_broadcast_once

from app.services.websocket_manager import ConnectionManager
async def heartbeat_once(self):
    dead_sockets = set()
    for socket in list(self.active_sockets):
        try:
            await socket.send_json({"type": "heartbeat"})
        except Exception:
            dead_sockets.add(socket)
    for socket in dead_sockets:
        self.disconnect(socket)

ConnectionManager.heartbeat_once = heartbeat_once

if __name__ == "__main__":
    asyncio.run(test_telemetry_flow())
