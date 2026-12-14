import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Event
from unittest.mock import Mock
from uuid import uuid4

import httpx2
import pytest
from fastapi import HTTPException
from sqlalchemy import CheckConstraint, MetaData, create_engine, event, select, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker

from app.db.base import Base
from app.db.session import get_session
from app.main import app
from app.models.entities import Evaluation, EvaluationResult, PipelineRun
from app.models.status import EvaluationStatus, ExecutionMode, JenkinsPhase, PipelineStatus, Provider
from app.schemas.applications import ApplicationConfig
from app.schemas.operations import EvaluationCreate, EvaluationReport
from app.services.applications import create_application
from app.services.evaluations import create_evaluation
from app.services.jenkins import BUILD_JOB, DEPLOY_JOB, RUN_PARAMETER, Build, Execution, JenkinsError
from app.services.jenkins_workflow import JenkinsWorker, Observation
from app.services.kubernetes_isolation import WorkloadIdentity, namespace_name

TIME = "2026-12-06T12:00:00+00:00"
DIGEST = "sha256:" + "b" * 64
COMMIT = "c" * 40


@compiles(JSONB, "sqlite")
def sqlite_json(_type, _compiler, **_kwargs):
    return "JSON"


class Scenario:
    def __init__(self, sessions, payload):
        self.sessions = sessions
        self.client = Mock(timeout=1)
        self.client.stages.return_value = [{"name": "Build image", "status": "SUCCESS"}]
        self.client.reconcile.return_value = None
        self.now = datetime.now(timezone.utc)
        self.worker = self.new_worker()
        self.payload = payload
        with sessions() as session:
            self.application_id = create_application(session, ApplicationConfig.model_validate(payload)).id

    def new_worker(self):
        return JenkinsWorker(self.sessions, self.client, poll_interval=1, cloud_enabled=True, clock=lambda: self.now)

    def start(self, providers=None, *, mode=ExecutionMode.CLOUD):
        with self.sessions() as session:
            self.evaluation_id = create_evaluation(
                session, EvaluationCreate(application_id=self.application_id, execution_mode=mode, providers=providers),
                jenkins_workflow_timeout=90, cloud_enabled=True,
            ).id
        self.now += timedelta(seconds=1)
        assert not self.client.trigger.called
        return self.get_run()

    def get_run(self, phase=JenkinsPhase.BUILD):
        with self.sessions() as session:
            return session.scalar(select(PipelineRun).where(
                PipelineRun.evaluation_id == self.evaluation_id, PipelineRun.jenkins_phase == phase,
            ))

    def get_evaluation(self):
        with self.sessions() as session:
            evaluation = session.get(Evaluation, self.evaluation_id)
            list(evaluation.results)
            return evaluation

    def tick(self, seconds=4):
        self.now += timedelta(seconds=seconds)
        assert self.worker.tick()

    def archive(self, build_number=7):
        build_id = uuid4()
        repository = f"ghcr.io/example/cloudfusion-{self.application_id.hex}"
        params = self.client.trigger.call_args_list[0].args[1]
        config = json.loads(params["APPLICATION_CONFIG"])
        evidence = {"schema_version": 1}
        if params["EXECUTION_MODE"] == "CLOUD":
            evidence = {"schema_version": 2, "execution_mode": "CLOUD", "platforms": {
                "linux/amd64": {"manifest_digest": DIGEST, "config_digest": "sha256:" + "2" * 64,
                                "smoke_test": "native"},
            }}
        return {**evidence, "status": "published", "application_id": str(self.application_id),
                "operation_id": str(self.evaluation_id), "operation_kind": "evaluation",
                "build_number": build_number, "application_config": config, "image_repository": repository,
                "build_id": str(build_id), "commit_sha": COMMIT, "image_digest": DIGEST,
                "image_tag": f"{COMMIT}-{build_id.hex}", "image_reference": f"{repository}@{DIGEST}",
                "published_at": TIME}

    def provider_report(self, archive, fail=None):
        rows = []
        for provider in archive["application_config"]["target_providers"]:
            namespace = namespace_name(WorkloadIdentity(
                self.application_id, "evaluation", self.evaluation_id, Provider(provider),
            ))
            rows.append({
                "provider": provider, "namespace": namespace, "helm_release": "workload",
                "operation_kind": "evaluation", "operation_id": str(self.evaluation_id),
                "application_id": str(self.application_id), "image_digest": DIGEST,
                "status": "failed" if provider == fail else "succeeded", "readiness_status": "ready",
                "health_status": "failed" if provider == fail else "healthy", "rollback_status": "not_needed",
                "started_at": TIME, "finished_at": TIME, "error": "secret-from-controller",
            })
            if archive["schema_version"] == 2:
                digest_kind = "manifest_digest" if provider == "AWS" else "config_digest"
                rows[-1].update(cpu_architecture="amd64",
                                runtime_image_digests=[archive["platforms"]["linux/amd64"][digest_kind]])
        return {"schema_version": 2, "execution_mode": "CLOUD", "status": "partial" if fail else "succeeded", "publish_build_number": 7,
                "image_reference": archive["image_reference"], "providers": rows, "started_at": TIME,
                "finished_at": TIME}

    def publish(self, *, result="SUCCESS", artifact_changes=None):
        self.client.trigger.return_value = 123
        self.tick()
        assert self.get_run().status == PipelineStatus.QUEUED
        self.client.queue.return_value = Execution(123, 7)
        self.client.build.return_value = Build(7, None, 1000)
        self.tick()
        assert self.get_run().status == PipelineStatus.RUNNING
        assert self.get_run().jenkins_build_number == 7
        archive = self.archive()
        self.client.build.return_value = Build(7, result, 1000)
        self.client.artifact.return_value = archive | (artifact_changes or {})
        self.tick()
        return archive


@pytest.fixture
def scenario(tmp_path, application_payload):
    engine = create_engine(f"sqlite:///{tmp_path / 'workflow.db'}")

    @event.listens_for(engine, "connect")
    def foreign_keys(connection, _record):
        connection.execute("PRAGMA foreign_keys=ON")

    metadata = MetaData(naming_convention=Base.metadata.naming_convention)
    for table in Base.metadata.sorted_tables:
        copied = table.to_metadata(metadata)
        for constraint in copied.constraints:
            if isinstance(constraint, CheckConstraint) and " ~ " in str(constraint.sqltext):
                constraint.sqltext = text(str(constraint.sqltext).replace(" ~ ", " REGEXP "))
        for index in copied.indexes:
            index.dialect_options["sqlite"]["where"] = index.dialect_options["postgresql"]["where"]
    metadata.create_all(engine)
    try:
        yield Scenario(sessionmaker(engine, expire_on_commit=False), application_payload)
    finally:
        engine.dispose()


@pytest.mark.parametrize("failed", [None, "OCI"])
def test_build_to_deploy_persists_independent_results(scenario, failed):
    run = scenario.start()
    archive = scenario.publish()
    assert scenario.get_run().status == PipelineStatus.COMPLETED
    assert scenario.get_run().validated_artifact["image_reference"] == archive["image_reference"]
    preparation = scenario.get_run(JenkinsPhase.PREPARATION)
    assert preparation.status == PipelineStatus.PENDING
    scenario.client.trigger.return_value = 124
    scenario.tick()
    assert scenario.client.trigger.call_args_list[0].args[0] == BUILD_JOB
    assert scenario.client.trigger.call_args.args == (
        DEPLOY_JOB, {RUN_PARAMETER: str(preparation.id), "PUBLISH_BUILD_NUMBER": "7", "EXECUTION_MODE": "CLOUD"},
    )
    scenario.client.queue.return_value = Execution(124, 8)
    scenario.client.build.return_value = Build(8, "FAILURE" if failed else "SUCCESS", 1001)
    artifact = scenario.provider_report(archive, fail=failed)
    scenario.client.artifact.return_value = artifact
    scenario.tick()
    evaluation = scenario.get_evaluation()
    assert evaluation.status == (EvaluationStatus.PARTIAL if failed else EvaluationStatus.INFRASTRUCTURE_READY)
    assert evaluation.git_commit == COMMIT and evaluation.image_digest == DIGEST
    assert evaluation.completed_at and evaluation.started_at
    assert [item.preparation["status"] for item in evaluation.results] == [
        "succeeded", "failed" if failed else "succeeded",
    ]
    assert all(item.compatibility_status == "PENDING" and item.estimated_cost is None for item in evaluation.results)
    assert all("error" not in item.preparation for item in evaluation.results)
    report = EvaluationReport.model_validate(evaluation).model_dump(mode="json")
    assert report["execution_mode"] == "CLOUD"
    assert report["image_digest"] == archive["image_digest"]
    assert report["local_preparation"] is None
    for result, row in zip(report["results"], artifact["providers"], strict=True):
        assert result["provider"] == row["provider"]
        for key in ("namespace", "status", "cpu_architecture", "runtime_image_digests", "readiness_status", "health_status"):
            assert result["preparation"][key] == row[key]
        assert result["performance_metrics"] is None
    assert scenario.get_run(JenkinsPhase.PREPARATION).validated_artifact
    assert scenario.get_run().id == run.id
    assert scenario.client.trigger.call_count == 2
    assert not scenario.worker.tick()


@pytest.mark.parametrize("outcome", ["succeeded", "failed", "unavailable", "wrong_mode"])
def test_local_validation_persists_one_result_and_dispatches_each_job_once(scenario, outcome):
    scenario.start(mode=ExecutionMode.LOCAL)
    assert not scenario.get_evaluation().results
    archive = scenario.publish()
    assert archive["application_config"]["target_providers"] == ["AWS", "OCI"]
    scenario.client.trigger.return_value = 124
    scenario.tick()
    assert scenario.client.trigger.call_args.args[1]["EXECUTION_MODE"] == "LOCAL"
    scenario.client.queue.return_value = Execution(124, 8)
    scenario.client.build.return_value = Build(8, "SUCCESS" if outcome == "succeeded" else "FAILURE", 1001)
    report = scenario.provider_report(archive)
    row = report.pop("providers")[0]
    del row["provider"]
    row["namespace"] = namespace_name(WorkloadIdentity(scenario.application_id, "evaluation", scenario.evaluation_id, "local"))
    report.update(execution_mode="CLOUD" if outcome == "wrong_mode" else "LOCAL", local=row)
    if outcome != "succeeded":
        report["status"] = "failed"
        row.update(status="failed", health_status="failed", error={"stage": "HTTP health", "message": "secret"})
    if outcome == "unavailable":
        report["error_code"] = "local_unavailable"
        row.update(status="not_run", health_status="not_checked", readiness_status="not_checked", error=None)
    scenario.client.artifact.return_value = report
    scenario.tick()
    evaluation = scenario.get_evaluation()
    assert evaluation.status == (EvaluationStatus.LOCAL_VALIDATED if outcome == "succeeded" else EvaluationStatus.FAILED)
    assert not evaluation.results
    assert evaluation.image_digest == DIGEST
    if outcome == "wrong_mode":
        assert evaluation.local_preparation is None
    else:
        assert evaluation.local_preparation["status"] == row["status"]
    if outcome == "failed":
        assert evaluation.local_preparation["failure_stage"] == "HTTP health"
        assert "secret" not in str(evaluation.local_preparation)
    if outcome == "unavailable":
        assert "local Kind cluster" in scenario.get_run(JenkinsPhase.PREPARATION).detail
    assert [call.args[0] for call in scenario.client.trigger.call_args_list] == [BUILD_JOB, DEPLOY_JOB]
    assert not scenario.worker.tick()


@pytest.mark.parametrize(("result", "changes"), [
    ("FAILURE", {}), ("ABORTED", {}), ("SUCCESS", {"operation_id": str(uuid4())}),
    ("SUCCESS", {"application_id": str(uuid4())}), ("SUCCESS", {"image_reference": "ghcr.io/other:latest"}),
    ("SUCCESS", {"build_number": 99}), ("SUCCESS", {"application_config": {"branch": "other"}}),
])
def test_failed_or_invalid_build_never_dispatches_deployment(scenario, result, changes):
    scenario.start()
    scenario.publish(result=result, artifact_changes=changes)
    assert scenario.get_evaluation().status == EvaluationStatus.FAILED
    assert scenario.get_run(JenkinsPhase.PREPARATION) is None
    assert scenario.get_run().jenkins_result == result
    assert scenario.client.trigger.call_count == 1


def test_provider_subset_and_foreign_deployment_artifact(scenario):
    scenario.start([Provider.OCI])
    archive = scenario.publish()
    assert archive["application_config"]["target_providers"] == ["OCI"]
    assert scenario.get_evaluation().configuration_snapshot["target_providers"] == ["AWS", "OCI"]
    scenario.client.trigger.return_value = 124
    scenario.tick()
    scenario.client.queue.return_value = Execution(124, 8)
    scenario.client.build.return_value = Build(8, "SUCCESS", 1001)
    report = scenario.provider_report(archive)
    report["providers"][0]["namespace"] = "cf-other-operation"
    scenario.client.artifact.return_value = report
    scenario.tick()
    assert scenario.get_evaluation().results[0].preparation is None
    assert scenario.get_run(JenkinsPhase.PREPARATION).status == PipelineStatus.FAILED


def test_ambiguous_preparation_dispatch_is_not_repeated_after_restart(scenario):
    scenario.start()
    scenario.publish()
    preparation = scenario.get_run(JenkinsPhase.PREPARATION)
    scenario.client.trigger.side_effect = JenkinsError("ambiguous")
    scenario.tick()
    scenario.worker = scenario.new_worker()
    scenario.client.reconcile.return_value = Execution(125, 9)
    scenario.client.build.return_value = Build(9, None, 1000)
    scenario.tick()
    assert scenario.get_run(JenkinsPhase.PREPARATION).jenkins_build_number == 9
    scenario.client.reconcile.assert_called_with(DEPLOY_JOB, preparation.id)
    assert scenario.client.trigger.call_count == 2


def test_queue_cancellation(scenario):
    scenario.start()
    scenario.client.trigger.return_value = 123
    scenario.tick()
    scenario.client.queue.return_value = Execution(123, cancelled=True)
    scenario.tick()
    assert scenario.get_run().status == PipelineStatus.CANCELLED
    assert scenario.get_evaluation().status == EvaluationStatus.FAILED
    assert scenario.get_run(JenkinsPhase.PREPARATION) is None


def test_historical_evaluation_keeps_its_provider_history(scenario):
    with scenario.sessions.begin() as session:
        historical = Evaluation(
            application_id=scenario.application_id,
            configuration_snapshot=ApplicationConfig.model_validate(scenario.payload).model_dump(mode="json"),
            status=EvaluationStatus.INFRASTRUCTURE_READY,
            image_digest=DIGEST,
            results=[EvaluationResult(provider=Provider.AWS), EvaluationResult(provider=Provider.OCI)],
        )
        session.add(historical)
        session.flush()
        scenario.evaluation_id = historical.id

    report = EvaluationReport.model_validate(scenario.get_evaluation()).model_dump(mode="json")
    assert report["execution_mode"] is None
    assert report["local_preparation"] is None
    assert report["status"] == "INFRASTRUCTURE_READY"
    assert report["image_digest"] == DIGEST
    assert report["providers"] == ["AWS", "OCI"]
    assert [row["provider"] for row in report["results"]] == ["AWS", "OCI"]
    assert not scenario.worker.tick()


def test_historical_cloud_report_preserves_recorded_oci_architecture(scenario):
    with scenario.sessions.begin() as session:
        historical = Evaluation(
            application_id=scenario.application_id,
            configuration_snapshot=ApplicationConfig.model_validate(scenario.payload).model_dump(mode="json"),
            execution_mode=ExecutionMode.CLOUD,
            status=EvaluationStatus.INFRASTRUCTURE_READY,
            image_digest=DIGEST,
            results=[EvaluationResult(
                provider=Provider.OCI,
                preparation={"namespace": "app-historical-oci", "status": "succeeded",
                             "readiness_status": "ready", "health_status": "healthy", "rollback_status": "not_needed",
                             "cpu_architecture": "arm64", "runtime_image_digests": [DIGEST],
                             "started_at": TIME, "finished_at": TIME},
                performance_metrics={"cpu_architecture": "arm64"},
            )],
        )
        session.add(historical)
        session.flush()
        scenario.evaluation_id = historical.id

    report = EvaluationReport.model_validate(scenario.get_evaluation()).model_dump(mode="json")
    assert report["execution_mode"] == "CLOUD"
    result, = report["results"]
    assert result["provider"] == "OCI"
    assert result["preparation"]["cpu_architecture"] == "arm64"
    assert result["performance_metrics"]["cpu_architecture"] == "arm64"


def test_cloud_result_rejects_unverified_runtime_digest(scenario):
    scenario.start([Provider.OCI])
    archive = scenario.publish()
    scenario.client.trigger.return_value = 124
    scenario.tick()
    scenario.client.queue.return_value = Execution(124, 8)
    scenario.client.build.return_value = Build(8, "SUCCESS", 1001)
    report = scenario.provider_report(archive)
    report["providers"][0]["runtime_image_digests"] = ["sha256:" + "3" * 64]
    scenario.client.artifact.return_value = report

    scenario.tick()

    evaluation = scenario.get_evaluation()
    assert evaluation.status == EvaluationStatus.FAILED
    assert evaluation.results[0].preparation is None


def test_ambiguous_dispatch_recovers_after_restart_and_temporary_outage(scenario):
    run = scenario.start()
    scenario.client.trigger.side_effect = JenkinsError("ambiguous")
    scenario.tick()
    assert scenario.get_run().status == PipelineStatus.RECONCILIATION_REQUIRED
    scenario.worker = scenario.new_worker()
    scenario.client.reconcile.side_effect = [JenkinsError("unavailable"), Execution(76, 8)]
    scenario.tick()
    assert "unavailable" in scenario.get_run().detail
    scenario.client.build.return_value = Build(8, None, 1000)
    scenario.tick(seconds=10)
    assert scenario.get_run().status == PipelineStatus.RUNNING
    assert scenario.get_run().jenkins_queue_id == 76
    assert scenario.get_run().jenkins_build_number == 8
    scenario.client.reconcile.assert_called_with(BUILD_JOB, run.id)
    assert scenario.client.trigger.call_count == 1


def test_worker_crash_before_receipt_uses_lease_and_reconciles(scenario):
    run = scenario.start()
    claim = scenario.worker.claim()
    assert scenario.get_run().status == PipelineStatus.DISPATCHING
    assert scenario.new_worker().claim() is None
    scenario.now = claim.deadline - timedelta(seconds=1)
    worker = scenario.new_worker()
    replacement = worker.claim()
    assert replacement.id == claim.id and replacement.token != claim.token
    scenario.client.reconcile.return_value = Execution(5)
    worker.save(replacement, worker.observe(replacement))
    scenario.worker.save(claim, Observation(PipelineStatus.QUEUED, execution=Execution(99)))
    assert scenario.get_run().jenkins_queue_id == 5
    assert not scenario.client.trigger.called
    assert scenario.client.reconcile.call_count == 1


def test_concurrent_worker_cannot_duplicate_an_in_flight_post(scenario):
    scenario.start()
    began, release = Event(), Event()

    def trigger(*_args):
        began.set()
        assert release.wait(5)
        return 91

    scenario.client.trigger.side_effect = trigger
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(scenario.worker.tick)
        try:
            assert began.wait(5)
            # The first worker's transaction has committed while its HTTP request is blocked.
            assert scenario.get_run().status == PipelineStatus.DISPATCHING
            assert not scenario.new_worker().tick()
        finally:
            release.set()
        assert first.result()
    assert scenario.get_run().jenkins_queue_id == 91
    assert scenario.client.trigger.call_count == 1


def test_deadline_leaves_unidentified_execution_protected(scenario):
    scenario.start()
    scenario.client.trigger.side_effect = JenkinsError("ambiguous")
    scenario.tick()
    scenario.tick(seconds=100)
    assert scenario.get_run().status == PipelineStatus.TIMED_OUT
    assert scenario.get_run().next_poll_at is None
    assert scenario.get_evaluation().status == EvaluationStatus.RECONCILIATION_REQUIRED
    with scenario.sessions() as session, pytest.raises(HTTPException) as exc:
        create_evaluation(session, EvaluationCreate(application_id=scenario.application_id), jenkins_workflow_timeout=60)
    assert exc.value.status_code == 409
    assert scenario.client.trigger.call_count == 1


def test_api_commits_before_worker_and_exposes_sanitized_status(scenario, monkeypatch):
    async def isolated_session():
        with scenario.sessions() as session:
            yield session

    async def run_inline(function, /, *args, **kwargs):
        return function(*args, **kwargs)

    # The isolated ASGI test loop uses an in-process executor for the sync route functions.
    monkeypatch.setattr("fastapi.routing.run_in_threadpool", run_inline)
    monkeypatch.setitem(app.dependency_overrides, get_session, isolated_session)
    monkeypatch.setattr(app.state, "settings", Mock(jenkins_enabled=True, jenkins_workflow_timeout=90,
                                                     jenkins_cloud_enabled=False))

    async def check():
        async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url="http://testing") as client:
            for mode, status in (("CLOUD", 409), ("KIND", 422)):
                rejected = await client.post("/api/v1/evaluations", json={
                    "application_id": str(scenario.application_id), "execution_mode": mode,
                })
                assert rejected.status_code == status
            assert (await client.get("/api/v1/pipeline-runs")).json() == []
            response = await client.post("/api/v1/evaluations", json={"application_id": str(scenario.application_id)})
            assert response.status_code == 201, response.text
            scenario.evaluation_id = response.json()["id"]
            assert response.json()["status"] == "PENDING"
            assert not scenario.client.trigger.called
            runs = (await client.get("/api/v1/pipeline-runs")).json()
            assert runs[0]["application_id"] == str(scenario.application_id)
            scenario.client.trigger.side_effect = JenkinsError("access")
            scenario.tick()
            run = await client.get(f"/api/v1/pipeline-runs/{runs[0]['id']}")
            assert run.json()["status"] == "FAILED"
            assert "denied access" in run.json()["detail"]
            assert "lease_token" not in run.json()
            assert "validated_artifact" not in run.json()
            report = await client.get(f"/api/v1/evaluations/{scenario.evaluation_id}/report")
            assert report.json()["status"] == "FAILED"
            assert report.json()["execution_mode"] == "LOCAL"
            assert report.json()["results"] == []
            assert report.json()["local_preparation"] is None

    asyncio.run(asyncio.wait_for(check(), timeout=15))
