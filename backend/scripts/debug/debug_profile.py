import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db
from app.services.student_service import StudentService

async def main():
    profile = await StudentService.get_full_profile('23n31a6645')
    import json
    print(json.dumps(profile, indent=2, default=str))

if __name__ == '__main__':
    asyncio.run(main())
