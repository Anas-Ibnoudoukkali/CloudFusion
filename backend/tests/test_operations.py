from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from uuid import UUID, uuid4
from types import SimpleNamespace

import pytest

from app.models.entities import Application, Deployment, Evaluation
from app.main import app
from app.models.status import CompatibilityStatus, EvaluationStatus

EVALUATIONS = "/api/v1/evaluations"
DEPLOYMENTS = "/api/v1/deployments"
APPLICATIONS = "/api/v1/applications"
PIPELINE_RUNS = "/api/v1/pipeline-runs"
DIGEST = "sha256:" + "a" * 64


@pytest.fixture
def cloud_client(client, monkeypatch):
    # TestClient's lifespan has already started with the integration disabled.
    monkeypatch.setattr(app.state, "settings", SimpleNamespace(
        jenkins_enabled=True, jenkins_workflow_timeout=90, jenkins_cloud_enabled=True,
    ))
    return client


@pytest.fixture
def evaluation(cloud_client, registered_application):
    response = cloud_client.post(EVALUATIONS, json={"application_id": registered_application["id"], "execution_mode": "CLOUD"})
    assert response.status_code == 201, response.text
    return response.json()


@pytest.fixture
def evaluated_application(evaluation, db_sessions):
    with db_sessions.begin() as session:
        row = session.get(Evaluation, UUID(evaluation["id"]))
        row.status = EvaluationStatus.PARTIAL
        row.image_digest = DIGEST
        row.git_commit = "b" * 40
        aws, oci = row.results
        aws.compatibility_status = CompatibilityStatus.PASSED
        aws.compatibility_details = {"required_checks": {"dockerfile": True, "http": True}}
        aws.performance_metrics = {
            "average_response_time_ms": 50,
            "p95_latency_ms": 85,
            "requests_per_second": 200,
            "error_rate": 0.005,
        }
        aws.resource_metrics = {
            "average_cpu_cores": 0.2,
            "peak_cpu_cores": 0.4,
            "average_memory_bytes": 25_000_000,
            "peak_memory_bytes": 40_000_000,
            "cpu_throttled_seconds": 0.1,
            "pod_restarts": 0,
        }
        aws.infrastructure_details = {"provisioning_seconds": 40}
        aws.estimated_cost = Decimal("0.5125")
        aws.pricing_assumptions = {"region": "us-east-1", "currency": "USD", "period": "hour"}
        oci.compatibility_status = CompatibilityStatus.FAILED
        oci.errors = ["Test fixture compatibility failure"]

    return {"application_id": evaluation["application_id"], "evaluation_id": evaluation["id"]}


def test_evaluation_creation_and_snapshot(client, application_payload, evaluation):
    assert evaluation["status"] == "PENDING"
    assert evaluation["providers"] == ["AWS", "OCI"]
    assert evaluation["git_commit"] is None
    assert evaluation["image_digest"] is None
    assert client.get(EVALUATIONS).json() == [evaluation]

    application_id = evaluation["application_id"]
    response = client.put(
        f"{APPLICATIONS}/{application_id}", json=application_payload | {"branch": "release", "port": 9090},
    )
    assert response.status_code == 200
    persisted = client.get(f"{EVALUATIONS}/{evaluation['id']}").json()
    assert persisted == evaluation
    assert persisted["configuration_snapshot"]["branch"] == "main"
    assert persisted["configuration_snapshot"]["port"] == 8080

    report = client.get(f"{EVALUATIONS}/{evaluation['id']}/report").json()
    assert {result["compatibility_status"] for result in report["results"]} == {"PENDING"}
    assert all(result["estimated_cost"] is None for result in report["results"])


def test_evaluation_registers_only_requested_providers(cloud_client, registered_application):
    response = cloud_client.post(EVALUATIONS, json={
        "application_id": registered_application["id"], "providers": ["OCI"], "execution_mode": "CLOUD",
    })
    assert response.status_code == 201
    assert response.json()["providers"] == ["OCI"]
    assert response.json()["configuration_snapshot"]["target_providers"] == ["AWS", "OCI"]


def test_evaluation_rejects_bad_configuration_and_provider_selection(
    client, registered_application, application_payload, db_sessions,
):
    application_id = registered_application["id"]
    assert client.post(EVALUATIONS, json={"application_id": str(uuid4())}).status_code == 404
    assert client.put(
        f"{APPLICATIONS}/{application_id}", json=application_payload | {"target_providers": ["AWS"]},
    ).status_code == 200
    for providers in ([], ["OCI"], ["GCP"], ["AWS", "AWS"]):
        response = client.post(EVALUATIONS, json={
            "application_id": application_id, "providers": providers, "execution_mode": "CLOUD",
        })
        assert response.status_code == 422

    with db_sessions.begin() as session:
        application = session.get(Application, UUID(application_id))
        application.configuration = application.configuration | {"port": 0}
    assert client.post(EVALUATIONS, json={"application_id": application_id}).status_code == 409
    assert client.get(EVALUATIONS).json() == []


def test_evaluation_conflicts_and_status_handling(client, evaluation, db_sessions):
    payload = {"application_id": evaluation["application_id"]}
    for status in (EvaluationStatus.PENDING, EvaluationStatus.QUEUED, EvaluationStatus.CLEANING_UP):
        with db_sessions.begin() as session:
            session.get(Evaluation, UUID(evaluation["id"])).status = status
        assert client.post(EVALUATIONS, json=payload).status_code == 409

    with db_sessions.begin() as session:
        session.get(Evaluation, UUID(evaluation["id"])).status = EvaluationStatus.FAILED
    assert client.post(EVALUATIONS, json=payload).status_code == 201


def test_concurrent_evaluation_requests_create_exactly_one_intent(client, registered_application):
    payload = {"application_id": registered_application["id"]}
    with ThreadPoolExecutor(max_workers=2) as executor:
        requests = [executor.submit(client.post, EVALUATIONS, json=payload) for _ in range(2)]
        statuses = sorted(request.result().status_code for request in requests)

    assert statuses == [201, 409]
    assert len(client.get(EVALUATIONS).json()) == 1
    assert len(client.get(PIPELINE_RUNS).json()) == 1


def test_partial_report_preserves_per_provider_metrics(client, evaluated_application):
    evaluation_id = evaluated_application["evaluation_id"]
    response = client.get(f"{EVALUATIONS}/{evaluation_id}/report")
    assert response.status_code == 200
    report = response.json()
    assert report["status"] == "PARTIAL"
    aws, oci = report["results"]
    assert aws["provider"] == "AWS"
    assert aws["performance_metrics"]["p95_latency_ms"] == 85
    assert aws["resource_metrics"]["pod_restarts"] == 0
    assert aws["infrastructure_details"]["provisioning_seconds"] == 40
    assert aws["estimated_cost"] == "0.5125"
    assert aws["pricing_assumptions"]["region"] == "us-east-1"
    assert oci["provider"] == "OCI"
    assert oci["compatibility_status"] == "FAILED"
    assert oci["performance_metrics"] is None
    assert oci["errors"] == ["Test fixture compatibility failure"]


def test_deployment_requires_eligible_evaluation(client, evaluation):
    payload = {
        "application_id": evaluation["application_id"], "evaluation_id": evaluation["id"],
        "provider": "AWS",
    }
    assert client.post(DEPLOYMENTS, json=payload).status_code == 409
    assert client.post(DEPLOYMENTS, json=payload | {"evaluation_id": str(uuid4())}).status_code == 404
    assert client.post(DEPLOYMENTS, json=payload | {"provider": "GCP"}).status_code == 422
    assert client.post(DEPLOYMENTS, json=payload | {"image_digest": DIGEST}).status_code == 422


def test_deployment_rejects_failed_provider_and_bad_digest(client, evaluated_application, db_sessions):
    assert client.post(DEPLOYMENTS, json=evaluated_application | {"provider": "OCI"}).status_code == 409
    payload = evaluated_application | {"provider": "AWS"}
    with db_sessions.begin() as session:
        session.get(Evaluation, UUID(payload["evaluation_id"])).image_digest = "latest"
    assert client.post(DEPLOYMENTS, json=payload).json() == {
        "detail": "Evaluation has no valid image digest",
    }

    with db_sessions.begin() as session:
        evaluation = session.get(Evaluation, UUID(payload["evaluation_id"]))
        evaluation.image_digest = DIGEST
        evaluation.results[0].compatibility_details = {"required_checks": {"http": False}}
    assert client.post(DEPLOYMENTS, json=payload).status_code == 409
    assert client.get(DEPLOYMENTS).json() == []


def test_deployment_requires_evaluation_for_same_application(
    client, evaluated_application, application_payload,
):
    other_app = client.post(APPLICATIONS, json=application_payload | {"name": "Other app"}).json()
    response = client.post(DEPLOYMENTS, json=evaluated_application | {
        "application_id": other_app["id"], "provider": "AWS",
    })
    assert response.status_code == 404


def test_deployment_and_undeployment_persist_pipeline_intents(client, evaluated_application, db_sessions):
    payload = evaluated_application | {"provider": "AWS"}
    response = client.post(DEPLOYMENTS, json=payload)
    assert response.status_code == 201
    deployment = response.json()
    assert deployment["status"] == "PENDING"
    assert deployment["image_digest"] == DIGEST
    assert deployment["endpoint_url"] is None
    assert client.post(DEPLOYMENTS, json=payload).status_code == 409
    assert client.post(EVALUATIONS, json={"application_id": payload["application_id"]}).status_code == 409
    assert client.get(DEPLOYMENTS).json() == [deployment]

    path = f"{DEPLOYMENTS}/{deployment['id']}"
    assert client.get(path).json() == deployment
    for _ in range(2):
        response = client.delete(path)
        assert response.status_code == 202
        assert response.json()["status"] == "UNDEPLOYMENT_REQUESTED"

    with db_sessions() as session:
        persisted = session.get(Deployment, UUID(deployment["id"]))
        assert persisted.provider == "AWS"
        assert persisted.status == "UNDEPLOYMENT_REQUESTED"

    runs = client.get(PIPELINE_RUNS).json()
    assert len(runs) == 3
    by_type = {run["pipeline_type"]: run for run in runs}
    assert by_type["DEPLOYMENT"]["status"] == "CANCELLED"
    undeployment = by_type["UNDEPLOYMENT"]
    assert undeployment["status"] == "PENDING"
    assert undeployment["jenkins_build_number"] is None
    assert client.get(f"{PIPELINE_RUNS}/{undeployment['id']}").json() == undeployment

    dashboard = client.get("/api/v1/dashboard").json()
    assert dashboard["applications"]["total"] == 1
    assert dashboard["evaluations"]["total"] == 1
    assert dashboard["evaluations"]["by_status"]["PARTIAL"] == 1
    assert dashboard["deployments"]["total"] == 1
    assert dashboard["deployments"]["by_status"]["UNDEPLOYMENT_REQUESTED"] == 1


def test_active_evaluation_blocks_deployment_from_previous_result(client, evaluated_application):
    assert client.post(EVALUATIONS, json={
        "application_id": evaluated_application["application_id"],
    }).status_code == 201
    assert client.post(DEPLOYMENTS, json=evaluated_application | {"provider": "AWS"}).status_code == 409


def test_missing_operations(client):
    missing = uuid4()
    for path in (
        f"{EVALUATIONS}/{missing}", f"{EVALUATIONS}/{missing}/report",
        f"{DEPLOYMENTS}/{missing}", f"{PIPELINE_RUNS}/{missing}",
    ):
        assert client.get(path).status_code == 404
    assert client.delete(f"{DEPLOYMENTS}/{missing}").status_code == 404
