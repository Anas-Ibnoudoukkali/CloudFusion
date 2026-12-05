from fastapi.testclient import TestClient

from app.main import app


def test_root_returns_application_info() -> None:
    with TestClient(app) as client:
        response = client.get("/")

    assert response.status_code == 200
    assert response.json() == {"name": "CloudFusion API", "version": "1.0.0"}


def test_health_returns_ok() -> None:
    with TestClient(app) as client:
        response = client.get("/api/v1/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
