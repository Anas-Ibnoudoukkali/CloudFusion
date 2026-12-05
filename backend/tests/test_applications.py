from uuid import UUID, uuid4

import pytest
import yaml

from app.models.entities import Application, Evaluation
from app.models.status import EvaluationStatus

APPLICATIONS = "/api/v1/applications"


def test_application_crud(client, registered_application, application_payload, db_sessions):
    application_id = registered_application["id"]
    path = f"{APPLICATIONS}/{application_id}"
    assert registered_application["port"] == 8080
    assert client.get(APPLICATIONS).json() == [registered_application]
    assert client.get(path).json() == registered_application

    response = client.put(path, json=application_payload | {"branch": "release/v2", "port": 8000})
    assert response.status_code == 200
    assert response.json()["port"] == 8000
    assert response.json()["branch"] == "release/v2"
    assert response.json()["id"] == application_id

    with db_sessions() as session:
        application = session.get(Application, UUID(application_id))
        assert application.branch == "release/v2"
        assert application.configuration["port"] == 8000

    assert client.delete(path).status_code == 204
    assert client.get(path).status_code == 404
    assert client.get(APPLICATIONS).json() == []


@pytest.mark.parametrize("change", [
    {"repository_url": "https://secret@github.com/example/repo"},
    {"repository_url": "https://github.com.evil.example/example/repo"},
    {"branch": "-invalid"},
    {"dockerfile_path": "../Dockerfile"},
    {"build_context": "/tmp/example"},
    {"port": 65536},
    {"replicas": 11},
    {"resources": {"cpu_request": "500m", "cpu_limit": "100m"}},
    {"resources": {"cpu_limit": "5000m"}},
    {"resources": {"memory_limit": "9Gi"}},
    {"health_check_endpoint": "//example.com"},
    {"target_providers": ["AWS", "AWS"]},
    {"target_providers": ["GCP"]},
    {"performance": {"endpoint": "http://example.com/"}},
    {"performance": {"concurrent_users": 201}},
    {"performance": {"duration_seconds": 601}},
    {"performance": {"max_p95_latency_ms": 0}},
    {"performance": {"max_error_rate": 1.01}},
    {"credentials": {"token": "unaccepted-token"}},
])
def test_invalid_configuration(client, application_payload, change):
    response = client.post(APPLICATIONS, json=application_payload | change)
    assert response.status_code == 422
    assert "secret@" not in response.text
    assert "unaccepted-token" not in response.text


def test_yaml_export(client, registered_application):
    response = client.get(f"{APPLICATIONS}/{registered_application['id']}/config")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/yaml")
    assert response.headers["content-disposition"] == 'attachment; filename="cloudfusion.yaml"'
    assert yaml.safe_load(response.text) == {
        "apiVersion": "cloudfusion.io/v1",
        "kind": "Application",
        "spec": {
            key: value for key, value in registered_application.items()
            if key not in {"id", "created_at", "updated_at"}
        },
    }


def test_application_deletion_preserves_active_and_completed_history(
    client, registered_application, db_sessions,
):
    application_id = UUID(registered_application["id"])
    with db_sessions.begin() as session:
        evaluation = Evaluation(application_id=application_id, configuration_snapshot={})
        session.add(evaluation)
    path = f"{APPLICATIONS}/{application_id}"
    assert client.delete(path).status_code == 409

    with db_sessions.begin() as session:
        session.get(Evaluation, evaluation.id).status = EvaluationStatus.COMPLETED
    assert client.delete(path).status_code == 409
    assert client.get(path).status_code == 200


def test_application_missing_and_invalid_id(client):
    assert client.get(f"{APPLICATIONS}/{uuid4()}/config").status_code == 404
    assert client.get(f"{APPLICATIONS}/invalid").status_code == 422


def test_application_cors_preflight(client):
    origin = "http://localhost:5173"
    response = client.options(APPLICATIONS, headers={
        "Origin": origin,
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "content-type",
    })
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == origin
