import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db

# 1. CORRECT SLOT TIMES (24-Hour Format)
SLOT_TIMES = {
    "1": ("09:30", "10:20"),
    "2": ("10:20", "11:10"),
    # Bio Break: 11:10 - 11:20
    "3": ("11:20", "12:10"),
    # Lunch Break: 12:10 - 12:50
    "4": ("12:50", "13:50"),
    "5": ("13:50", "14:50"),
    "6": ("14:50", "15:50"),
}

# 2. DATA SOURCE (Combined from user's latest JSON)
TIMETABLE_DATA = {
    "timetables": [
        {
            "meta": {
                "sec_id": "ci_2025_c",
                "room": "4211",
                "teacher": "Mr. K. MAHESH BABU",
                "phone": "9110390203",
            },
            "allocations": {
                "FSD": ("R22A0513", ["Mr. Md.AZHAR"]),
                "BDA": ("R22A0517", ["K.Mahesh Babu"]),
                "KRR": ("R22A6604", ["P SREEJA REDDY"]),
                "IOTA": ("R22A6951", ["Dr Arun Kumar"]),
                "SL": ("R22A0519", ["M Vinay"]),
                "PSD": ("R22A0085", ["H&S"]),
            },
            "schedule": {
                "Monday": ["SL", "BDA", "IOTA", "FSD", "SL", "KRR"],
                "Tuesday": ["BDA", "KRR", "FSD", "SL", "FSD", "IOTA"],
                "Wednesday": ["IOTA", "SL", "KRR", "BDA", "KRR", "FSD"],
                "Thursday": ["FSD", "IOTA", "BDA", "KRR", "SL", "IOTA"],
                "Friday": ["FSD", "BDA", "IOTA", "KRR", "BDA", "SL"],
                "Saturday": ["KRR", "IOTA", "BDA", "SL", "FSD", "FSD"],
            },
        },
        {
            "meta": {
                "sec_id": "ci_2025_a",
                "room": "4208",
                "teacher": "MS. T ANUSHA",
                "phone": "9849031424",
            },
            "allocations": {
                "FSD": ("R22A0513", ["Mr.MD.AZHAR"]),
                "BDA": ("R22A0517", ["DR GURUNADHAM"]),
                "KRR": ("R22A6604", ["MS. T ANUSHA"]),
                "IOTA": ("R22A6951", ["Dr GOWRI SHANKAR RAO"]),
                "SL": ("R22A0519", ["MS. SK. MUBEEN TAJ"]),
                "PDS": ("R22A0085", ["H&S"]),
                "PSD": ("R22A0085", ["H&S"]),  # Alias handling
            },
            "schedule": {
                "Monday": ["BDA", "SL", "IOTA", "KRR", "FSD", "BDA"],
                "Tuesday": ["IOTA", "SL", "KRR", "IOTA", "BDA", "FSD"],
                "Wednesday": ["FSD", "SL", "IOTA", "BDA", "KRR", "SL"],
                "Thursday": ["KRR", "SL", "FSD", "BDA", "FSD", "IOTA"],
                "Friday": ["IOTA", "KRR", "SL", "FSD", "KRR", "BDA"],
                "Saturday": ["KRR", "FSD", "SL", "KRR", "BDA", "PDS"],
            },
        },
        {
            "meta": {
                "sec_id": "ci_2025_d",
                "room": "4212",
                "teacher": "P.SWAPNA",
                "phone": "9494714451",
            },
            "allocations": {
                "FSD": ("R22A0513", ["M.VAMSI KRISHNA"]),
                "BDA": ("R22A0517", ["Dr GURUNATHAM"]),
                "KRR": ("R22A6604", ["P SREEJA REDDY"]),
                "IOTA": ("R22A6951", ["K Bhavana"]),
                "SL": ("R22A0519", ["Ms. PRIYA ANKIT"]),
                "PSD": ("R22A0085", ["H&S"]),
            },
            "schedule": {
                "Monday": ["IOTA", "KRR", "BDA", "SL", "KRR", "FSD"],
                "Tuesday": ["BDA", "SL", "IOTA", "KRR", "SL", "FSD"],
                "Wednesday": ["FSD", "KRR", "SL", "BDA", "IOTA", "BDA"],
                "Thursday": ["KRR", "FSD", "IOTA", "FSD", "BDA", "SL"],
                "Friday": ["SL", "KRR", "IOTA", "BDA", "FSD", "IOTA"],
                "Saturday": ["FSD", "BDA", "KRR", "SL", "IOTA", "PSD"],
            },
        },
        {
            "meta": {
                "sec_id": "ci_2025_b",
                "room": "4210",
                "teacher": "Ms. Sk. MUBEEN TAJ",
                "phone": "9100565687",
            },
            "allocations": {
                "FSD": ("R22A0513", ["Ms. P SWAPNA"]),
                "BDA": ("R22A0517", ["Dr. M GAYATRI"]),
                "KRR": ("R22A6604", ["MS. T ANUSHA"]),
                "SL": ("R22A0519", ["Ms. Sk. MUBEEN TAJ"]),
                "IOTA": ("R22A6951", ["Dr Arun Kumar"]),
                "IOT & A": ("R22A6951", ["Dr Arun Kumar"]),
                "PSD": ("R22A0085", ["H&S"]),
            },
            "schedule": {
                "Monday": ["FSD", "IOTA", "KRR", "SL", "IOTA", "BDA"],
                "Tuesday": ["KRR", "FSD", "BDA", "IOTA", "KRR", "SL"],
                "Wednesday": ["SL", "KRR", "IOTA", "FSD", "SL", "BDA"],
                "Thursday": ["KRR", "FSD", "SL", "IOTA", "BDA", "FSD"],
                "Friday": ["SL", "KRR", "BDA", "IOTA", "BDA", "FSD"],
                "Saturday": ["FSD", "SL", "IOT & A", "BDA", "KRR", "PSD"],
            },
        },
    ]
}


def slugify(text):
    return text.lower().replace(" ", "_").replace(".", "").replace("&", "and")


async def run():
    print("🧹 Cleaning up old timetable slots...")
    # Delete all documents in timetable_slots
    slots_ref = db.collection("timetable_slots")
    docs = slots_ref.stream()
    async for doc in docs:
        await slots_ref.document(doc.id).delete()
    print("✅ Database cleared.")

    print("🚀 Populating normalized timetable slots...")

    for entry in TIMETABLE_DATA["timetables"]:
        meta = entry["meta"]
        allocs = entry["allocations"]
        schedule = entry["schedule"]
        sec_id = meta["sec_id"]
        room_id = f"room_{meta['room']}"

        print(f"   Processing Section: {sec_id}")

        for day, aliases in schedule.items():
            for i, alias in enumerate(aliases):
                slot_num = str(i + 1)
                if alias in allocs:
                    sub_id, faculty_names = allocs[alias]
                    start_t, end_t = SLOT_TIMES[slot_num]

                    # Convert names to IDs
                    faculty_ids = [
                        f"faculty_{slugify(name)}" for name in faculty_names if name != "H&S"
                    ]

                    slot_id = f"slot_{sec_id}_{day[:3].lower()}_{slot_num}"

                    doc_data = {
                        "section_id": sec_id,
                        "classroom_id": room_id,
                        "day_of_week": day,
                        "slot_number": int(slot_num),
                        "start_time": start_t,
                        "end_time": end_t,
                        "subject_id": sub_id,
                        "faculty_ids": faculty_ids,
                        "is_lab": False,  # Theory slots
                    }

                    await slots_ref.document(slot_id).set(doc_data)

    print("\n📊 Final Summary:")
    print("   Collection: timetable_slots")
    print("   Structure: Flat NoSQL documents")
    print("   Timings: Exact 24-hour mappings (Paper Aligned)")
    print("   Faculty: Array-based (faculty_ids)")


if __name__ == "__main__":
    asyncio.run(run())
