import httpx
import pytest

from main import app


@pytest.mark.asyncio
async def test_root_health():
    """Baseline check that the API starts and responds"""
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.get("/")

    assert response.status_code == 200
    assert response.json()["message"] == "IntelliAttend API is running"


if __name__ == "__main__":
    import asyncio

    asyncio.run(test_root_health())
