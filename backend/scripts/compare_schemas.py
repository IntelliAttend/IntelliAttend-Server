import asyncio

async def compare_schemas():
    print("--- Friday Slot (Sample) ---")
    
    if friday_slots:
        print(f"Friday Slot {friday_slots[0].id}: {friday_slots[0].to_dict()}")
    else:
        print("No Friday slots found for CSE-45")

if __name__ == "__main__":
    asyncio.run(compare_schemas())
