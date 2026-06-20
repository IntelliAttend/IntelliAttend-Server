import asyncio
import os
import sys

# Add backend to path
sys.path.append(os.getcwd())


async def fix_database():

    student_id_upper = "23N31A6645"
    student_id_lower = "23n31a6645"


    if doc_upper.exists:
        data = doc_upper.to_dict()
        # Merge into lowercase document
        print(f"Data merged from {student_id_upper} to {student_id_lower}")

        # Also ensure the name is correct in the 'users' collection
        if user_doc.exists:
            )
            print(f"User name updated in 'users' collection for {student_id_lower}")
    else:
        print(f"Uppercase document {student_id_upper} not found.")


if __name__ == "__main__":
    asyncio.run(fix_database())
