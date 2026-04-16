import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db

STUDENTS_B = [
    "23N31A6667",
    "23N31A6668",
    "23N31A6669",
    "23N31A6670",
    "23N31A6671",
    "23N31A6672",
    "23N31A6673",
    "23N31A6674",
    "23N31A6675",
    "23N31A6676",
    "23N31A6678",
    "23N31A6679",
    "23N31A6680",
    "23N31A6681",
    "23N31A6682",
    "23N31A6683",
    "23N31A6684",
    "23N31A6686",
    "23N31A6687",
    "23N31A6688",
    "23N31A6689",
    "23N31A6690",
    "23N31A6692",
    "23N31A6693",
    "23N31A6694",
    "23N31A6695",
    "23N31A6696",
    "23N31A6697",
    "23N31A6698",
    "23N31A6699",
    "23N31A66A0",
    "23N31A66A1",
    "23N31A66A2",
    "23N31A66A3",
    "23N31A66A4",
    "23N31A66A5",
    "23N31A66A6",
    "23N31A66A7",
    "23N31A66A8",
    "23N31A66A9",
    "23N31A66B0",
    "23N31A66B1",
    "23N31A66B2",
    "23N31A66B3",
    "23N31A66B4",
    "23N31A66B5",
    "23N31A66B6",
    "23N31A66B7",
    "23N31A66B8",
    "23N31A66B9",
    "23N31A66C0",
    "23N31A66C1",
    "23N31A66C2",
    "23N31A66C3",
    "23N31A66C4",
    "23N31A66C5",
    "23N31A66C6",
    "23N31A66C7",
    "23N31A66C8",
    "23N31A66C9",
    "23N31A66D0",
    "23N31A66D1",
    "23N31A66D2",
    "24N35A6607",
    "24N35A6609",
    "24N35A6610",
    "24N35A6611",
    "24N35A6612",
    "24N35A6613",
]


async def run():
    print(f"Checking for {len(STUDENTS_B)} roll numbers...")
    found_count = 0
    for roll in STUDENTS_B:
        doc = await db.collection("students").document(roll).get()
        if doc.exists:
            found_count += 1
            data = doc.to_dict()
            print(f"Found {roll}: Section {data.get('section_id')}, Name {data.get('name')}")

    print(
        f"\nSummary: Found {found_count} of {len(STUDENTS_B)} roll numbers in students collection."
    )


if __name__ == "__main__":
    asyncio.run(run())
