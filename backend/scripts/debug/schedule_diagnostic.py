import asyncio
import os
import sys
from datetime import datetime

# Add backend to path
sys.path.append(os.getcwd())

async def deep_diagnostic():
    email = "23n31a6645@mrcet.ac.in"
    
    print(f"🔍 DIAGNOSTIC FOR: {email}")
    
    # 1. Check Collections
    
    
    print(f"--- Section ID Mismatch Check ---")
    print(f"Users Collection SID:    {u_sid}")
    print(f"Students Collection SID: {s_sid}")
    print(f"Profiles Collection SID: {p_sid}")

    # 2. Check Timetable Slots for THESE sections
    sections_to_check = {u_sid, s_sid, p_sid} - {"MISSING", None}
    print(f"\n--- Timetable Check for Sections: {sections_to_check} ---")
    
    for sid in sections_to_check:
        print(f"Section '{sid}': {len(slots)} slots found in database.")
        if len(slots) > 0:
            # Show a sample slot to verify day/time
            sample = slots[0].to_dict()

    # 3. List TOP 5 Active Sections in Timetable (to see what is actually working)
    print("\n--- Valid Active Sections in Database ---")
    active_sids = set()
    for slot in active_slots:
    print(f"Active SIDs found in slots: {active_sids}")

if __name__ == "__main__":
    asyncio.run(deep_diagnostic())
