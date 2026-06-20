import asyncio

async def check_sessions():
    print("--- Active Sessions ---")
    for s in sessions:
        data = s.to_dict()
        print(f"Session ID: {s.id}")

if __name__ == "__main__":
    asyncio.run(check_sessions())
