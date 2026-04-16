import asyncio
import os
import sys
from datetime import UTC, datetime, timedelta

from jose import jwt

# Add project root to path
sys.path.append(os.getcwd())

from app.core.config import settings


def generate_test_jwt(email, role):
    payload = {
        "sub": email,
        "role": role,
        "email": email,
        "id": email,
        "exp": datetime.now(UTC) + timedelta(hours=1),
        "type": "access",
    }
    token = jwt.encode(payload, settings.JWT_SECRET, algorithm=settings.JWT_ALGORITHM)
    return token


if __name__ == "__main__":
    email = "fac99@mrcet.ac.in"
    token = generate_test_jwt(email, "faculty")
    print(f"\n--- TEST JWT FOR {email} ---")
    print(token)
    print("--- USE THIS IN Authorization: Bearer <TOKEN> ---\n")
