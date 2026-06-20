import asyncio
import os
import sys

# Add backend to path
sys.path.append(os.getcwd())


async def check_both():

    print(f"UPPER EXISTS: {d1.exists}")
    print(f"lower EXISTS: {d2.exists}")
    if d1.exists:
        print(f"UPPER DATA: {d1.to_dict()}")
    if d2.exists:
        print(f"lower DATA: {d2.to_dict()}")


if __name__ == "__main__":
    asyncio.run(check_both())
