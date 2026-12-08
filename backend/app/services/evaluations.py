from datetime import timedelta
from uuid import UUID

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.models.entities import Evaluation, EvaluationResult, PipelineRun
from app.models.status import ACTIVE_DEPLOYMENT_STATUSES, DeploymentStatus, ExecutionMode, JenkinsPhase, PipelineType
from app.schemas.operations import EvaluationCreate
from app.services.applications import get_application, read_configuration
from app.services.jenkins import DETAILS
from app.services.jenkins_workflow import new_run, now_utc
from app.services.operations import require_no_active_evaluation, require_no_deployment_in_statuses

BUSY_DEPLOYMENTS = tuple(
    status for status in ACTIVE_DEPLOYMENT_STATUSES if status != DeploymentStatus.DEPLOYED
)


def list_evaluations(session: Session) -> list[Evaluation]:
    query = (
        select(Evaluation)
        .options(selectinload(Evaluation.results))
        .order_by(Evaluation.created_at.desc(), Evaluation.id)
    )
    return list(session.scalars(query))


def get_evaluation(session: Session, evaluation_id: UUID) -> Evaluation:
    evaluation = session.get(Evaluation, evaluation_id, options=[selectinload(Evaluation.results)])
    if evaluation is None:
        raise HTTPException(status_code=404, detail="Evaluation not found")
    return evaluation


def create_evaluation(
    session: Session, request: EvaluationCreate, *, jenkins_workflow_timeout: int | None = None,
    cloud_enabled: bool = False,
) -> Evaluation:
    application = get_application(session, request.application_id, lock=True)
    require_no_active_evaluation(session, application.id)
    require_no_deployment_in_statuses(session, application.id, BUSY_DEPLOYMENTS)

    try:
        config = read_configuration(application)
    except ValidationError:
        raise HTTPException(status_code=409, detail="Stored application configuration is invalid") from None

    providers = []
    if request.execution_mode == ExecutionMode.CLOUD:
        providers = sorted(request.providers if request.providers is not None else config.target_providers)
        if not set(providers).issubset(config.target_providers):
            raise HTTPException(status_code=422, detail="Select providers configured for this application")
        if not cloud_enabled or jenkins_workflow_timeout is None:
            raise HTTPException(status_code=409, detail=DETAILS["cloud_unavailable"])

    if jenkins_workflow_timeout is None:
        pipeline = PipelineRun(pipeline_type=PipelineType.EVALUATION)
    else:
        now = now_utc()
        pipeline = new_run(JenkinsPhase.BUILD, now, now + timedelta(seconds=jenkins_workflow_timeout))

    evaluation = Evaluation(
        application_id=application.id,
        execution_mode=request.execution_mode,
        configuration_snapshot=config.model_dump(mode="json"),
        results=[EvaluationResult(provider=provider) for provider in providers],
        pipeline_runs=[pipeline],
    )
    session.add(evaluation)
    session.commit()
    return evaluation
