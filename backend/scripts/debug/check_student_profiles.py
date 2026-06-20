import asyncio
import os
import sys

# Add backend to path
sys.path.append(os.getcwd())

async def check_student_profiles():
    email = "23n31a6645@mrcet.ac.in"
    print(f"Student Profile (Email: {email}) | Exists: {doc.exists}")
    if doc.exists:
        print(f"  Data: {doc.to_dict()}")

if __name__ == "__main__":
    asyncio.run(check_student_profiles())
