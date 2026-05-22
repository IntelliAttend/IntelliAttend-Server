#!/usr/bin/env python3
"""Query today's timetable from Firestore and display timings."""

import asyncio
import os
import sys

script_dir = os.path.dirname(os.path.abspath(__file__))
backend_root = os.path.abspath(os.path.join(script_dir, ".."))
os.chdir(backend_root)
sys.path.insert(0, backend_root)

from datetime import datetime, UTC

from app.core.firebase import initialize_firebase

initialize_firebase()

from app.core.firebase import db

EXPECTED = {
    1: ("09:30", "10:20"),
    2: ("10:20", "11:10"),
    3: ("11:20", "12:10"),
    4: ("12:50", "13:50"),
    5: ("13:50", "14:50"),
    6: ("14:50", "15:50"),
}


async def main():
    today = datetime.now(UTC)
    day_name = today.strftime("%A")
    print(f"Today: {day_name}, {today.strftime('%Y-%m-%d')}")
    print(f"Current time: {today.strftime('%H:%M')}\n")

    slots_ref = db.collection("timetable_slots")
    query = slots_ref.where("day_of_week", "==", day_name)

    docs = []
    async for doc in query.stream():
        data = doc.to_dict()
        data["_id"] = doc.id
        docs.append(data)

    docs.sort(key=lambda d: (d.get("start_time", "99:99"), d.get("section_id", "")))

    print(f"Found {len(docs)} slots for {day_name}:\n")
    print(f"{'ID':<40} {'Section':<20} {'Room':<12} {'Time':<16} {'Subject':<10} {'Period':<7}")
    print("-" * 105)
    for d in docs:
        slot_id = d.get("_id", "?")[:38]
        section = d.get("section_id", "?")
        room = d.get("classroom_id", d.get("room_number", "?"))
        start = d.get("start_time", "?")
        end = d.get("end_time", "?")
        subject = d.get("subject_id", "?")
        period = d.get("period", d.get("slot_number", "?"))
        print(f"{slot_id:<40} {section:<20} {room:<12} {start}-{end:<9} {subject:<10} {period!s:<7}")

    print()
    print("Expected timings (day shift):")
    for p in range(1, 7):
        print(f"  Period {p}: {EXPECTED[p][0]} - {EXPECTED[p][1]}")

    print()
    print(f"{'Section':<22} Per1            Per2            Per3            Per4            Per5            Per6")
    print("-" * 120)

    sections = {}
    for d in docs:
        sec = d.get("section_id", "?")
        p = d.get("period") or d.get("slot_number")
        if p is None:
            continue
        p = int(p)
        if sec not in sections:
            sections[sec] = {}
        sections[sec][p] = (d.get("start_time", "?"), d.get("end_time", "?"), d.get("classroom_id", ""))

    mismatches = 0
    for sec in sorted(sections.keys()):
        row = f"{sec:<22} "
        for p in range(1, 7):
            if p in sections[sec]:
                s, e, r = sections[sec][p]
                exp_s, exp_e = EXPECTED.get(p, ("?", "?"))
                ok = s == exp_s and e == exp_e
                if not ok:
                    mismatches += 1
                marker = "✓" if ok else "✗"
                row += f"{s}-{e} {marker:<6} "
            else:
                row += f"{'—':<16} "
        print(row)

    print()
    if mismatches:
        print(f"⚠️  {mismatches} slots have non-standard timings (may be evening shift):")
        for sec in sorted(sections.keys()):
            for p in range(1, 7):
                if p in sections[sec]:
                    s, e, r = sections[sec][p]
                    exp_s, exp_e = EXPECTED.get(p, ("?", "?"))
                    if s != exp_s or e != exp_e:
                        print(f"   {sec} Period {p} ({r}): {s}-{e} (expected {exp_s}-{exp_e})")
        print()
        print("Non-standard timings may be correct for evening/batch sections.")
    else:
        print("✅ All slots match expected timings!")


if __name__ == "__main__":
    asyncio.run(main())
