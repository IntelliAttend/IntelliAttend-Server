import asyncio
import os

async def inspect_saturday():
    print("--- Checking SmartBoard Registrations ---")
    for board in boards:
        data = board.to_dict()
        print(f"Board ID: {board.id}")
    
    print("\n--- Checking Saturday Classes for CSE-45 ---")
    
    if slots_cse45:
        print(f"Found {len(slots_cse45)} slots for CSE-45 on Saturday:")
        for s in slots_cse45:
            print(f"  {s.id}: {s.to_dict()}")
    else:
        print("No slots found for CSE-45 on Saturday.")

    print("\n--- Checking Saturday Classes for CSE-LH-01 ---")
    
    if slots_lho1:
        print(f"Found {len(slots_lho1)} slots for CSE-LH-01 on Saturday:")
        for s in slots_lho1:
            print(f"  {s.id}: {s.to_dict()}")
    else:
        print("No slots found for CSE-LH-01 on Saturday.")

    # Also check Friday just in case
    print("\n--- Checking Friday Classes for CSE-45 (Verification) ---")
    if slots_friday:
        print(f"Found {len(slots_friday)} slots for CSE-45 on Friday.")
    else:
        print("No slots found for CSE-45 on Friday.")

if __name__ == "__main__":
    asyncio.run(inspect_saturday())
