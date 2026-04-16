import asyncio
import logging
import os

from google.cloud import firestore

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("SundayMocks")

os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = (
    "/Users/balaseetharamanjaneyulu/Dev/IntelliAttend-Server/backend/serviceAccountKey.json"
)


async def add_mocks():
    db = firestore.AsyncClient(project="intelliattend-a2564")
    logger.info("🚀 Injecting Sunday Mock classes for FAC03...")

    mocks = [
        {
            "slot_number": 1,
            "start_time": "09:30",
            "end_time": "10:20",
            "day_of_week": "Sunday",
            "faculty_ids": ["FAC03"],
            "subject_id": "R22A6951",  # Research Methodology (example)
            "section_id": "ci_2025_a",
            "classroom_id": "room_4208",
            "is_lab": False,
        },
        {
            "slot_number": 2,
            "start_time": "10:20",
            "end_time": "11:10",
            "day_of_week": "Sunday",
            "faculty_ids": ["FAC03"],
            "subject_id": "R22A6604",  # AI Lab (example)
            "section_id": "ci_2025_a",
            "classroom_id": "room_4208",
            "is_lab": True,
        },
        {
            "slot_number": 3,
            "start_time": "11:30",
            "end_time": "12:20",
            "day_of_week": "Sunday",
            "faculty_ids": ["FAC03"],
            "subject_id": "R22A6605",  # Software Engineering (example)
            "section_id": "ci_2025_a",
            "classroom_id": "room_4208",
            "is_lab": False,
        },
    ]

    for i, mock in enumerate(mocks, 1):
        doc_id = f"slot_mock_sunday_{i}_FAC03"
        await db.collection("timetable_slots").document(doc_id).set(mock)
        logger.info(f"✨ Injected mock slot: {doc_id}")

    logger.info("🏁 MOCK INJECTION COMPLETE.")


if __name__ == "__main__":
    asyncio.run(add_mocks())
