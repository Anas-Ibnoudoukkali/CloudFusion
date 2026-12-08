import asyncio

import httpx2

from app.main import app


async def get(path: str) -> httpx2.Response:
    async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url="http://test") as client:
        return await asyncio.wait_for(client.get(path), timeout=5)


def test_root_returns_application_info() -> None:
    response = asyncio.run(get("/"))

    assert response.status_code == 200
    assert response.json() == {"name": "CloudFusion API", "version": "1.0.0"}


def test_health_returns_ok() -> None:
    response = asyncio.run(get("/api/v1/health"))

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
