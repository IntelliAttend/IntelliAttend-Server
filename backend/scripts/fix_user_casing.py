import asyncio
from google.cloud import firestore
import os
import logging

# Setup logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("Migration")

os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = "/Users/balaseetharamanjaneyulu/Dev/IntelliAttend-Server/backend/intelliattend-a2564-firebase-adminsdk-fbsvc-7f2846438c.json"

async def migrate_collection(db, collection_name):
    logger.info(f"🚀 Starting migration for collection: {collection_name}")
    docs = db.collection(collection_name).stream()
    
    count = 0
    async for doc in docs:
        doc_id = doc.id
        data = doc.to_dict()
        
        # Determine if the record belongs to a student or faculty
        is_student = data.get("role") == "student" or collection_name == "students"
        is_faculty = data.get("role") == "faculty" or collection_name == "faculty"
        
        if is_student or is_faculty:
            # Strip common legacy suffixes and uppercase
            clean_id = doc_id.split("_")[0].upper()
            
            if doc_id != clean_id:
                logger.info(f"🔄 Cleaning {doc_id} -> {clean_id}")
                
                # Update data internal fields
                data["id"] = clean_id
                if "roll_number" in data:
                    data["roll_number"] = clean_id
                if "user_id" in data:
                    data["user_id"] = clean_id
                
                # Create new doc (clean ID)
                await db.collection(collection_name).document(clean_id).set(data, merge=True)
                
                # Delete old doc
                await db.collection(collection_name).document(doc_id).delete()
                count += 1
            elif doc_id != doc_id.upper():
                new_id = doc_id.upper()
                logger.info(f"🔄 Uppercasing {doc_id} -> {new_id}")
                data["id"] = new_id
                await db.collection(collection_name).document(new_id).set(data, merge=True)
                await db.collection(collection_name).document(doc_id).delete()
                count += 1
            
    logger.info(f"✅ Migration complete for {collection_name}. Migrated {count} documents.")

async def run_migration():
    db = firestore.AsyncClient(project="intelliattend-a2564")
    await migrate_collection(db, "users")
    await migrate_collection(db, "students")
    logger.info("🏁 ALL MIGRATIONS COMPLETE.")

if __name__ == "__main__":
    asyncio.run(run_migration())
