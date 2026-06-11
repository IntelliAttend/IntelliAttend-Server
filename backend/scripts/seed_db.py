import asyncio
import os
import sys
from datetime import datetime

# Add the backend directory to sys.path
sys.path.append(os.path.join(os.getcwd(), "backend"))

from app.core.firebase import db
from app.core.config import settings

async def seed_timetable():
    print("🌱 Seeding timetable_slots...")
    
    # Sample Faculty Emails
    faculty_1 = "faculty@mrcet.ac.in"
    faculty_2 = "dr.smith@mrcet.ac.in"
    
    slots = [
        # Monday
        {
            "subject_name": "Mobile Computing",
            "subject_code": "CSE-301",
            "room_number": "CI-301",
            "start_time": "09:00 AM",
            "end_time": "10:00 AM",
            "day_of_week": "Monday",
            "faculty_emails": [faculty_1, faculty_2],
            "section": "A",
            "department": "CSE"
        },
        {
            "subject_name": "Network Security",
            "subject_code": "CSE-302",
            "room_number": "CI-301",
            "start_time": "10:00 AM",
            "end_time": "11:00 AM",
            "day_of_week": "Monday",
            "faculty_emails": [faculty_1],
            "section": "A",
            "department": "CSE"
        },
        # Tuesday
        {
            "subject_name": "Artificial Intelligence",
            "subject_code": "CSE-401",
            "room_number": "CI-302",
            "start_time": "11:00 AM",
            "end_time": "12:00 PM",
            "day_of_week": "Tuesday",
            "faculty_emails": [faculty_1],
            "section": "B",
            "department": "CSE"
        },
        # Wednesday
        {
            "subject_name": "Data Mining",
            "subject_code": "CSE-305",
            "room_number": "CI-301",
            "start_time": "02:00 PM",
            "end_time": "03:00 PM",
            "day_of_week": "Wednesday",
            "faculty_emails": [faculty_1, "prof.jones@mrcet.ac.in"],
            "section": "A",
            "department": "CSE"
        },
    ]

    collection = db.collection("timetable_slots")
    
    # Clear existing (optional, but good for clean seeding)
    # Note: For production we would be careful, but this is a seed script.
    
    for slot in slots:
        doc_ref = collection.document()
        await doc_ref.set(slot)
        print(f"  ✅ Created slot: {slot['subject_name']} ({slot['day_of_week']} {slot['start_time']})")

async def seed_rooms():
    print("\n🏢 Seeding rooms...")
    
    rooms = [
        {
            "id": "CI-301",
            "room_name": "Computer Lab 1",
            "building": "Central IT",
            "floor": "3rd Floor",
            "gps_coords": {
                "lat": 17.5956,
                "lng": 78.4123,
                "radius": 50 # meters
            }
        },
        {
            "id": "CI-302",
            "room_name": "Seminar Hall A",
            "building": "Central IT",
            "floor": "3rd Floor",
            "gps_coords": {
                "lat": 17.5958,
                "lng": 78.4125,
                "radius": 30
            }
        },
        {
            "id": "EC-101",
            "room_name": "Electronics Lab",
            "building": "ECE Block",
            "floor": "Ground Floor",
            "gps_coords": {
                "lat": 17.5940,
                "lng": 78.4110,
                "radius": 40
            }
        }
    ]

    collection = db.collection("rooms")
    
    for room in rooms:
        doc_id = room.pop("id")
        await collection.document(doc_id).set(room)
        print(f"  ✅ Created room: {doc_id} ({room['room_name']})")

async def main():
    print("🚀 Starting Database Seeding...")
    await seed_timetable()
    await seed_rooms()
    print("\n✨ Seeding Complete!")

if __name__ == "__main__":
    asyncio.run(main())
