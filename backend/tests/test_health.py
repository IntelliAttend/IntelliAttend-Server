import pytest
import httpx
from unittest.mock import AsyncMock, patch, MagicMock
from main import app

@pytest.mark.asyncio
async def test_health_all_ready():
    """Verify health endpoints when Redis and Firestore are both functional."""
    # Mock Firestore document retrieval successfully
    mock_doc = MagicMock()
    mock_doc.get = AsyncMock()  # success

    # Mock Redis client ping successfully
    mock_redis = AsyncMock()
    mock_redis.ping = AsyncMock(return_value=True)

    with patch("app.core.firebase.db.collection") as mock_col, \
         patch("app.core.redis.get_redis", return_value=mock_redis):
        
        mock_col.return_value.document.return_value = mock_doc

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            response = await client.get("/health")
            
            assert response.status_code == 200
            data = response.json()
            assert data["status"] == "ok"
            assert data["dependencies"]["firestore"] == "ready"
            assert data["dependencies"]["redis"] == "ready"

@pytest.mark.asyncio
async def test_health_redis_down():
    """Verify health endpoint returns 503 when Redis is unavailable."""
    # Mock Firestore document retrieval successfully
    mock_doc = MagicMock()
    mock_doc.get = AsyncMock()

    # Mock Redis failure (either get_redis returns None or ping fails)
    with patch("app.core.firebase.db.collection") as mock_col, \
         patch("app.core.redis.get_redis", return_value=None):
        
        mock_col.return_value.document.return_value = mock_doc

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            response = await client.get("/health")
            
            assert response.status_code == 503
            data = response.json()
            assert data["status"] == "error"
            assert data["dependencies"]["firestore"] == "ready"
            assert data["dependencies"]["redis"] == "down"

@pytest.mark.asyncio
async def test_health_firestore_down():
    """Verify health endpoint returns 503 when Firestore is unavailable."""
    # Mock Firestore throwing exception
    mock_redis = AsyncMock()
    mock_redis.ping = AsyncMock(return_value=True)

    with patch("app.core.firebase.db.collection", side_effect=Exception("Firestore offline")), \
         patch("app.core.redis.get_redis", return_value=mock_redis):

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            response = await client.get("/health")
            
            assert response.status_code == 503
            data = response.json()
            assert data["status"] == "error"
            assert data["dependencies"]["firestore"] == "down"
            assert data["dependencies"]["redis"] == "ready"

@pytest.mark.asyncio
async def test_health_liveness():
    """Verify the simple liveness check endpoint."""
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.get("/health/live")
        
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "alive"
        assert "timestamp" in data

@pytest.mark.asyncio
async def test_health_readiness_both_ready():
    """Verify readiness check endpoint when everything is healthy."""
    mock_doc = MagicMock()
    mock_doc.get = AsyncMock()
    mock_redis = AsyncMock()
    mock_redis.ping = AsyncMock(return_value=True)

    with patch("app.core.firebase.db.collection") as mock_col, \
         patch("app.core.redis.get_redis", return_value=mock_redis):
        
        mock_col.return_value.document.return_value = mock_doc

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            response = await client.get("/health/ready")
            
            assert response.status_code == 200
            data = response.json()
            assert data["status"] == "ready"
            assert data["dependencies"]["firestore"] == "ready"
            assert data["dependencies"]["redis"] == "ready"
