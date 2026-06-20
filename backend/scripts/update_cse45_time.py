import asyncio
import os
import sys

sys.path.append(os.getcwd())



async def update_cse45_time():
    print("🔍 Finding CSE-45 Sunday slot...")


    if not docs:
        print("❌ No Sunday slot found for CSE-45")
        return

    for doc in docs:
        data = doc.to_dict()

            {
                "start_time": "22:22",
                "end_time": "23:22",
            }
        )
        print(f"✅ Updated slot '{doc.id}' to 22:22-23:22")

    print("🏁 Done!")


if __name__ == "__main__":
    asyncio.run(update_cse45_time())
