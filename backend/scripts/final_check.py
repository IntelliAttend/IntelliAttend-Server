import asyncio

async def final_check():
    print("--- Checking SmartBoard Registration ---")
    # Finding the specific board from the screenshot time
    for b in boards:
        data = b.to_dict()
        print(f"Board: {b.id}")

    print("\n--- Checking Saturday Slots for CSE-45 ---")
    
    if not slots:
        print("❌ NO SATURDAY SLOTS FOUND FOR CSE-45!")
    else:
        print(f"Found {len(slots)} Saturday slots:")
        for s in slots:
            data = s.to_dict()
            print(f"Slot ID: {s.id}")

if __name__ == "__main__":
    asyncio.run(final_check())
