"""Persist and reconcile CloudFusion evaluation preparation one Jenkins job at a time."""

import json
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from threading import Event
from uuid import UUID, uuid4

from sqlalchemy import or_, select
from sqlalchemy.orm import selectinload

from app.models.entities import Evaluation, PipelineRun
from app.models.status import EvaluationStatus, ExecutionMode, JenkinsPhase, PipelineStatus, PipelineType, Provider
from app.services.jenkins import (
    BUILD_JOB, DEPLOY_JOB, DETAILS, RUN_PARAMETER, Build, Execution, JenkinsError,
)
from app.services.jenkins_artifacts import build_artifact, deployment_artifact

LOGGER = logging.getLogger(__name__)
JOBS = {JenkinsPhase.BUILD: BUILD_JOB, JenkinsPhase.PREPARATION: DEPLOY_JOB}


def now_utc():
    return datetime.now(timezone.utc)


def as_utc(timestamp):
    return timestamp if timestamp.tzinfo else timestamp.replace(tzinfo=timezone.utc)


def new_run(phase, now, deadline):
    return PipelineRun(
        pipeline_type=PipelineType.EVALUATION, jenkins_phase=phase, jenkins_job_name=JOBS[phase],
        next_poll_at=now, deadline_at=deadline,
    )


@dataclass(frozen=True)
class Claim:
    id: UUID
    token: UUID
    status: PipelineStatus
    deadline: datetime
    phase: JenkinsPhase
    application_id: UUID
    evaluation_id: UUID
    mode: ExecutionMode | None
    providers: tuple[Provider, ...]
    configuration: dict
    queue_id: int | None
    number: int | None
    published: dict | None
    result: str | None


@dataclass(frozen=True)
class Observation:
    status: PipelineStatus
    code: str | None = None
    retry: bool = False
    execution: Execution | None = None
    build: Build | None = None
    stages: list | None = None
    artifact: dict | None = None


class JenkinsWorker:
    def __init__(self, sessions, client, *, poll_interval, cloud_enabled=False, clock=now_utc):
        self.sessions = sessions
        self.client = client
        self.interval = poll_interval
        self.clock = clock
        self.cloud_enabled = cloud_enabled
        # One iteration can make several bounded HTTP reads with a single retry each.
        self.lease_duration = timedelta(seconds=30 + 12 * client.timeout)

    def claim(self):
        now = self.clock()
        with self.sessions.begin() as session:
            run = session.scalar(select(PipelineRun).where(
                PipelineRun.jenkins_phase.is_not(None),
                PipelineRun.next_poll_at <= now,
                or_(PipelineRun.lease_expires_at.is_(None), PipelineRun.lease_expires_at <= now),
            ).order_by(PipelineRun.next_poll_at, PipelineRun.id).limit(1).with_for_update(skip_locked=True))
            if run is None:
                return None

            previous = run.status
            token = uuid4()
            run.lease_token = token
            run.lease_expires_at = now + self.lease_duration
            deadline = as_utc(run.deadline_at)
            if previous == PipelineStatus.PENDING and now < deadline:
                # Any future claim will reconcile this dispatch, even if the process dies before POST.
                run.status = PipelineStatus.DISPATCHING
            evaluation = session.get(Evaluation, run.evaluation_id, options=[selectinload(Evaluation.results)])
            providers = tuple(evaluation.providers)
            config = evaluation.configuration_snapshot
            if evaluation.execution_mode != ExecutionMode.LOCAL:
                config = config | {"target_providers": [str(p) for p in providers]}
            published = None
            if run.jenkins_phase == JenkinsPhase.PREPARATION:
                published = session.scalar(select(PipelineRun.validated_artifact).where(
                    PipelineRun.evaluation_id == evaluation.id, PipelineRun.jenkins_phase == JenkinsPhase.BUILD,
                    PipelineRun.status == PipelineStatus.COMPLETED,
                ))
            return Claim(
                run.id, token, previous, deadline, run.jenkins_phase, evaluation.application_id, evaluation.id,
                evaluation.execution_mode, providers, config, run.jenkins_queue_id, run.jenkins_build_number,
                published, run.jenkins_result,
            )

    def dispatch(self, claim, job):
        if claim.mode is None:
            return Observation(PipelineStatus.FAILED, "legacy")
        if claim.mode == ExecutionMode.CLOUD and not self.cloud_enabled:
            return Observation(PipelineStatus.FAILED, "cloud_unavailable")
        parameters = {RUN_PARAMETER: str(claim.id)}
        if claim.phase == JenkinsPhase.BUILD:
            parameters.update(
                APPLICATION_ID=str(claim.application_id), OPERATION_ID=str(claim.evaluation_id),
                OPERATION_KIND="evaluation", APPLICATION_CONFIG=json.dumps(claim.configuration, separators=(",", ":")),
                EXECUTION_MODE=claim.mode.value,
            )
        elif claim.published:
            parameters["PUBLISH_BUILD_NUMBER"] = str(claim.published["build_number"])
            parameters["EXECUTION_MODE"] = claim.mode.value
        else:
            return Observation(PipelineStatus.FAILED, "artifact")

        try:
            queue_id = self.client.trigger(job, parameters)
        except JenkinsError as error:
            if error.code in ("access", "not_found", "rejected"):
                return Observation(PipelineStatus.FAILED, error.code)
            return Observation(PipelineStatus.RECONCILIATION_REQUIRED, "ambiguous", retry=True)
        return Observation(PipelineStatus.QUEUED, execution=Execution(queue_id))

    def find_execution(self, claim, job):
        if claim.queue_id and claim.number is None:
            try:
                found = self.client.queue(job, claim.queue_id, claim.id)
                if found is not None:
                    return found
            except JenkinsError as error:
                if error.code != "not_found":
                    raise
        found = self.client.reconcile(job, claim.id)
        if found and ((claim.number and found.number != claim.number)
                      or (claim.queue_id and found.queue_id and found.queue_id != claim.queue_id)):
            raise JenkinsError("unidentified")
        return found

    def monitor_build(self, claim, job, execution):
        build = self.client.build(job, execution.number, claim.id)
        stages = self.client.stages(job, build.number)
        if build.result is None:
            return Observation(PipelineStatus.RUNNING, execution=execution, build=build, stages=stages)
        status = {
            "SUCCESS": PipelineStatus.COMPLETED,
            "ABORTED": PipelineStatus.ABORTED,
            "NOT_BUILT": PipelineStatus.CANCELLED,
        }.get(build.result, PipelineStatus.FAILED)
        code = {
            PipelineStatus.ABORTED: "aborted", PipelineStatus.CANCELLED: "cancelled", PipelineStatus.FAILED: "failed",
        }.get(status)

        artifact = None
        if status == PipelineStatus.COMPLETED or claim.phase == JenkinsPhase.PREPARATION:
            try:
                data = self.client.artifact(job, build.number)
                identity = {"application_id": claim.application_id, "evaluation_id": claim.evaluation_id}
                if claim.phase == JenkinsPhase.BUILD:
                    artifact = build_artifact(data, configuration=claim.configuration, number=build.number,
                                              mode=claim.mode, **identity)
                elif claim.published:
                    artifact = deployment_artifact(
                        data, mode=claim.mode, providers=claim.providers, published=claim.published,
                        jenkins_result=build.result, **identity,
                    )
                else:
                    raise JenkinsError("artifact")
            except JenkinsError as error:
                if error.code in ("access", "unavailable"):
                    return Observation(PipelineStatus.RUNNING, error.code, True, execution, build, stages)
                if status == PipelineStatus.COMPLETED:
                    status = PipelineStatus.FAILED
                if code is None or error.code != "not_found":
                    code = "artifact"
        if artifact:
            code = "partial" if artifact["status"] == "partial" else artifact.get("error_code") or code
        return Observation(status, code, execution=execution, build=build, stages=stages, artifact=artifact)

    def observe(self, claim):
        job = JOBS[claim.phase]
        if self.clock() >= claim.deadline:
            return Observation(PipelineStatus.TIMED_OUT, "timed_out")
        if claim.status == PipelineStatus.PENDING:
            return self.dispatch(claim, job)

        execution = None
        try:
            if claim.number and claim.status != PipelineStatus.RECONCILIATION_REQUIRED:
                return self.monitor_build(claim, job, Execution(claim.queue_id, claim.number))
            if execution := self.find_execution(claim, job):
                if execution.cancelled:
                    return Observation(PipelineStatus.CANCELLED, "cancelled", execution=execution)
                if execution.number:
                    return self.monitor_build(claim, job, execution)
                return Observation(PipelineStatus.QUEUED, execution=execution)
            return Observation(PipelineStatus.RECONCILIATION_REQUIRED, "unidentified", retry=True)
        except JenkinsError as error:
            if error.code in ("not_found", "unidentified") or claim.status == PipelineStatus.DISPATCHING:
                return Observation(PipelineStatus.RECONCILIATION_REQUIRED, error.code, retry=True, execution=execution)
            return Observation(claim.status, error.code, retry=True, execution=execution)

    def save(self, claim, observation):
        now = self.clock()
        with self.sessions.begin() as session:
            run = session.scalar(select(PipelineRun).where(
                PipelineRun.id == claim.id, PipelineRun.lease_token == claim.token,
                PipelineRun.lease_expires_at > now,
            ).with_for_update())
            if run is None:
                return
            evaluation = session.get(Evaluation, run.evaluation_id, options=[selectinload(Evaluation.results)],
                                     with_for_update=True)
            run.status = observation.status
            run.last_synced_at = now
            run.detail = DETAILS.get(observation.code)
            run.lease_token = run.lease_expires_at = None
            if observation.execution:
                run.jenkins_queue_id = observation.execution.queue_id or run.jenkins_queue_id
                run.jenkins_build_number = observation.execution.number or run.jenkins_build_number
                if run.jenkins_queue_id and run.queued_at is None:
                    run.queued_at = now
            if observation.build:
                run.jenkins_result = observation.build.result
                run.started_at = datetime.fromtimestamp(observation.build.timestamp_ms / 1000, tz=timezone.utc)
                if evaluation.started_at is None:
                    evaluation.started_at = run.started_at
            if observation.stages is not None:
                run.jenkins_stages = observation.stages
            run.poll_failures = min(6, run.poll_failures + 1) if observation.retry else 0

            if run.status in (PipelineStatus.QUEUED, PipelineStatus.RUNNING, PipelineStatus.RECONCILIATION_REQUIRED):
                interval = min(self.interval * 2**run.poll_failures, 120)
                run.next_poll_at = min(now + timedelta(seconds=interval), claim.deadline)
                if run.status == PipelineStatus.RECONCILIATION_REQUIRED:
                    evaluation.status = EvaluationStatus.RECONCILIATION_REQUIRED
                elif run.jenkins_phase == JenkinsPhase.PREPARATION:
                    evaluation.status = EvaluationStatus.DEPLOYING
                else:
                    evaluation.status = (EvaluationStatus.QUEUED if run.status == PipelineStatus.QUEUED
                                         else EvaluationStatus.BUILDING)
                return

            run.next_poll_at = None
            run.completed_at = now
            run.validated_artifact = observation.artifact
            if run.status == PipelineStatus.TIMED_OUT and claim.status != PipelineStatus.PENDING and not claim.result:
                # Keep the application protected until an operator confirms that Jenkins has stopped.
                evaluation.status = EvaluationStatus.RECONCILIATION_REQUIRED
                return
            if run.jenkins_phase == JenkinsPhase.BUILD and observation.artifact:
                run.git_commit = evaluation.git_commit = observation.artifact["commit_sha"]
                run.image_digest = evaluation.image_digest = observation.artifact["image_digest"]
                run.image_reference = observation.artifact["image_reference"]
                if claim.mode is None:
                    run.detail = DETAILS["legacy"]
                elif now < claim.deadline:
                    preparation = new_run(JenkinsPhase.PREPARATION, now, claim.deadline)
                    preparation.git_commit = run.git_commit
                    preparation.image_digest = run.image_digest
                    preparation.image_reference = run.image_reference
                    evaluation.pipeline_runs.append(preparation)
                    evaluation.status = EvaluationStatus.DEPLOYING
                    return
                else:
                    run.detail = DETAILS["timed_out"]
            if run.jenkins_phase == JenkinsPhase.PREPARATION and observation.artifact:
                self.save_preparation(evaluation, run, observation.artifact)
            else:
                evaluation.status = EvaluationStatus.FAILED
            evaluation.completed_at = now

    @staticmethod
    def save_preparation(evaluation, run, artifact):
        if evaluation.execution_mode == ExecutionMode.LOCAL:
            evaluation.local_preparation = artifact["local"]
            evaluation.status = (EvaluationStatus.LOCAL_VALIDATED if run.status == PipelineStatus.COMPLETED
                                 else EvaluationStatus.FAILED)
            return
        providers = artifact["providers"]
        for result in evaluation.results:
            result.preparation = providers[result.provider.value]
        ready = sum(row["status"] == "succeeded" for row in providers.values())
        if ready == len(providers) and run.status == PipelineStatus.COMPLETED:
            evaluation.status = EvaluationStatus.INFRASTRUCTURE_READY
        elif 0 < ready < len(providers):
            evaluation.status = EvaluationStatus.PARTIAL
        else:
            evaluation.status = EvaluationStatus.FAILED

    def tick(self):
        claim = self.claim()
        if claim is None:
            return False
        self.save(claim, self.observe(claim))
        return True

    def run(self, stop: Event):
        while not stop.is_set():
            try:
                if self.tick():
                    continue
            except Exception:
                # Exception messages and tracebacks from database adapters or HTTP libraries can contain secrets.
                LOGGER.error("Jenkins workflow synchronization failed. The worker will retry claimed work after its lease.")
            stop.wait(self.interval)
