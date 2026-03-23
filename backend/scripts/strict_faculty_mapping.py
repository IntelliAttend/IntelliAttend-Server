import asyncio
from google.cloud import firestore
import os
import logging

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("StrictMigration")

os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = "/Users/balaseetharamanjaneyulu/Dev/IntelliAttend-Server/backend/intelliattend-a2564-firebase-adminsdk-fbsvc-7f2846438c.json"

async def strict_mapping():
    db = firestore.AsyncClient(project="intelliattend-a2564")
    logger.info("🚀 Starting STRICT Faculty ID standardization...")
    
    # 1. Source all faculty records (identity ground truth)
    faculty_docs = await db.collection("faculty").get()
    
    source_records = []
    for doc in faculty_docs:
        # Avoid already migrated or junk IDs as sources
        did = doc.id.upper()
        if did in ["FACULTY", "FAC999", "FAC"] or (did.startswith("FAC") and len(did) == 5):
            continue
        
        data = doc.to_dict()
        source_records.append({
            "old_id": doc.id,
            "data": data,
            "name": (data.get("name") or data.get("display_name") or doc.id).strip()
        })

    # Sort deterministically
    source_records.sort(key=lambda x: (x["name"].lower(), x["old_id"]))
    
    logger.info(f"📋 Found {len(source_records)} faculty source records to map.")

    for i, rec in enumerate(source_records, 1):
        target_id = f"FAC{i:02d}"
        logger.info(f"✨ Mapping '{rec['name']}' -> {target_id}")
        
        data = rec["data"]
        data["id"] = target_id
        data["user_id"] = target_id
        data["role"] = "faculty"
        
        # Write to BOTH collections (Strictly Uppercase)
        await db.collection("faculty").document(target_id).set(data, merge=True)
        await db.collection("users").document(target_id).set(data, merge=True)
        
        # Delete the source
        await db.collection("faculty").document(rec["old_id"]).delete()
        await db.collection("users").document(rec["old_id"]).delete()
        
    # 2. Aggressive Junk Scrubbing
    junk_list = ["FACULTY", "faculty", "fac", "FAC", "FAC999", "fac999"]
    # Also scrub any lowercase 'facXX' docs
    extra_docs = await db.collection("faculty").get()
    for d in extra_docs:
        if d.id.startswith("fac") and d.id != d.id.upper():
            junk_list.append(d.id)
            
    user_extra = await db.collection("users").where("role", "==", "faculty").get()
    for d in user_extra:
        if d.id.startswith("fac") and d.id != d.id.upper():
            junk_list.append(d.id)

    for junk in set(junk_list):
        logger.info(f"🧹 Scrubbing junk: {junk}")
        await db.collection("faculty").document(junk).delete()
        await db.collection("users").document(junk).delete()

    logger.info("🏁 STRICT MIGRATION AND SCRUB COMPLETE.")

if __name__ == "__main__":
    asyncio.run(strict_mapping())
