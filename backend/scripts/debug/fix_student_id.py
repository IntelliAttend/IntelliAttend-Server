import asyncio
import os
import sys

# Add backend to path
sys.path.append(os.getcwd())

async def fix_student_id():
    from app.core.firebase import db
    old_id = "23N31A6645"
    new_id = "23n31a6645@mrcet.ac.in"
    
    old_doc = await db.collection("students").document(old_id).get()
    if old_doc.exists:
        data = old_doc.to_dict()
        await db.collection("students").document(new_id).set(data, merge=True)
        print(f"✅ Created document {new_id} in 'students' collection.")
        
        # Keep the old one for now just in case, or delete it if we are sure
        # await db.collection("students").document(old_id).delete()
    else:
        print(f"❌ Document {old_id} not found in 'students' collection.")

if __name__ == "__main__":
    asyncio.run(fix_student_id())
