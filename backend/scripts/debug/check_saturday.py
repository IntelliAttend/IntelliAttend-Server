import asyncio
import os
import sys

# Add backend to path
sys.path.append(os.getcwd())

async def check_saturday():
    sections = ['CSE-A', 'ci_2025_a', 'CSE_A_2025']
    print("📅 CHECKING SATURDAY SCHEDULE")
    
    for sid in sections:
        print(f"Section '{sid}': {len(slots)} slots for Saturday.")
        for s in slots:
            d = s.to_dict()

if __name__ == "__main__":
    asyncio.run(check_saturday())
