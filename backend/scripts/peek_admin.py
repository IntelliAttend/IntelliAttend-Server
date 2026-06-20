import asyncio

async def peek():
    print(f"USER DATA: {doc.to_dict()}")

if __name__ == "__main__":
    asyncio.run(peek())
