import asyncio

from app.core.firebase import db


async def get_doc():
    doc_id = "23n31a66q7"
    doc = await db.collection("students").document(doc_id).get()
    if doc.exists:
        data = doc.to_dict()
        print(f"Document {doc_id} found:")
        # Hide password hash
        if "password_hash" in data:
            data["password_hash"] = "[HIDDEN]"
        print(data)
    else:
        print(f"Document {doc_id} not found.")


if __name__ == "__main__":
    asyncio.run(get_doc())
