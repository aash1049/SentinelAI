import asyncio

import httpx

from app.main import app


async def make_request(path):
    transport = httpx.ASGITransport(app=app)

    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://test"
    ) as client:
        return await client.get(path)


def test_home():
    response = asyncio.run(make_request("/"))
    assert response.status_code == 200
    assert response.json()["project"] == "SentinelAI"


def test_health():
    response = asyncio.run(make_request("/health"))
    assert response.status_code == 200
    assert response.json()["status"] == "healthy"


def test_system_status():
    response = asyncio.run(make_request("/api/v1/status"))
    assert response.status_code == 200
    assert response.json()["backend"] == "running"


def test_prometheus_metrics():
    response = asyncio.run(make_request("/metrics"))
    assert response.status_code == 200
    assert "http_requests" in response.text


def test_database_and_redis_connections():
    response = asyncio.run(
        make_request("/api/v1/health/dependencies")
    )

    assert response.status_code == 200

    data = response.json()
    assert data["status"] == "healthy"
    assert data["dependencies"]["postgresql"] == "connected"
    assert data["dependencies"]["redis"] == "connected"
