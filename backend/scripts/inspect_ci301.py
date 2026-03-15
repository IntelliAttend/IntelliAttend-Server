
import asyncio
import os
import sys

# Add backend to sys.path
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.firebase import db

async def check():
    doc = await db.collection("rooms").document("CI-301").get()
    import json
    # Convert SERVER_TIMESTAMP or other non-serializable objects
    data = doc.to_dict()
    for k, v in data.items():
        if hasattr(v, "isoformat"):
            data[k] = v.isoformat()
        elif hasattr(v, "latitude"):
            data[k] = {"lat": v.latitude, "lon": v.longitude}
    print(data)

if __name__ == "__main__":
    asyncio.run(check())
