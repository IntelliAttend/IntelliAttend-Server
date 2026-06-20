import asyncio



async def run():
    found = False
    async for doc in docs:
        print(doc.to_dict())
        found = True
    if not found:
        print("No classrooms found")


if __name__ == "__main__":
    asyncio.run(run())
