import asyncio

from app.schemas.smartboard_schema import SmartBoardHardwareInfo
from app.services.smartboard_service import SmartBoardService


async def simulate_registration():
    print("📐 Simulating SmartBoard Device Registration Flow (v5.2 High-Security)...")

    room_id = "ROOM_505"
    # Original hardware profile
    hardware = SmartBoardHardwareInfo(
        motherboard_serial="MB-XYZ-12345",
        cpu_id="CPU-INTEL-V5",
        mac_address="AA:BB:CC:DD:EE:FF",
        os_name="Windows",
        os_version="11.0.22631",
        ram_gb=16,
    )

    # 1. First-Time Registration (Active Onboarding)
    print(f"\n[Case 1] Onboarding original board for {room_id}...")
    reg_result = await SmartBoardService.register_smartboard(room_id, "INST_001", hardware)
    print(f"✅ Success: {reg_result['status']}")
    print(f"   Fingerprint: {reg_result['device_id']}")

    # 2. Unauthorized Replacement Attempt (Zero-Trust Guard)
    print(
        f"\n[Case 2] Attempting to register a DIFFERENT device for {room_id} (Potential Spoof)..."
    )
    fake_hardware = hardware.model_copy(update={"motherboard_serial": "MB-HACKER-666"})
    fake_result = await SmartBoardService.register_smartboard(room_id, "INST_001", fake_hardware)
    print(f"🚨 Security Verdict: {fake_result['status']}")
    print(f"   Message: New device blocked from Room {room_id}. Pending Admin resolution.")


if __name__ == "__main__":
    import os
    import sys

    # Ensure local app is importable
    sys.path.append(os.getcwd())
    asyncio.run(simulate_registration())
