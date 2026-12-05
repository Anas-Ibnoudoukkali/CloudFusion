import re
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.models.entities import Deployment, PipelineRun
from app.models.status import (
    ACTIVE_DEPLOYMENT_STATUSES, CompatibilityStatus, DeploymentStatus, EvaluationStatus,
    PipelineStatus, PipelineType,
)
from app.schemas.operations import DeploymentCreate
from app.services.applications import get_application
from app.services.evaluations import get_evaluation
from app.services.operations import require_no_active_evaluation, require_no_deployment_in_statuses

DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
UNDEPLOYMENT_STATUSES = (
    DeploymentStatus.UNDEPLOYMENT_REQUESTED, DeploymentStatus.UNDEPLOYING,
)


def list_deployments(session: Session) -> list[Deployment]:
    query = select(Deployment).order_by(Deployment.created_at.desc(), Deployment.id)
    return list(session.scalars(query))


def get_deployment(session: Session, deployment_id: UUID) -> Deployment:
    deployment = session.get(Deployment, deployment_id)
    if deployment is None:
        raise HTTPException(status_code=404, detail="Deployment not found")
    return deployment


def create_deployment(session: Session, request: DeploymentCreate) -> Deployment:
    application = get_application(session, request.application_id, lock=True)
    evaluation = get_evaluation(session, request.evaluation_id)
    if evaluation.application_id != application.id:
        raise HTTPException(status_code=404, detail="Evaluation not found for this application")
    if evaluation.status not in (EvaluationStatus.COMPLETED, EvaluationStatus.PARTIAL):
        raise HTTPException(status_code=409, detail="Evaluation is not eligible for deployment")

    result = next((item for item in evaluation.results if item.provider == request.provider), None)
    checks = (result.compatibility_details or {}).get("required_checks") if result else None
    if (
        result is None
        or result.compatibility_status != CompatibilityStatus.PASSED
        or (checks is not None and (
            not isinstance(checks, dict) or any(passed is not True for passed in checks.values())
        ))
    ):
        raise HTTPException(status_code=409, detail="Provider has not passed mandatory compatibility checks")

    digest = evaluation.image_digest
    if not digest or not DIGEST.fullmatch(digest):
        raise HTTPException(status_code=409, detail="Evaluation has no valid image digest")

    require_no_active_evaluation(session, application.id)
    require_no_deployment_in_statuses(session, application.id, ACTIVE_DEPLOYMENT_STATUSES)
    deployment = Deployment(
        application_id=application.id,
        evaluation_id=evaluation.id,
        provider=request.provider,
        image_digest=digest,
        pipeline_runs=[PipelineRun(
            pipeline_type=PipelineType.DEPLOYMENT,
            git_commit=evaluation.git_commit,
            image_digest=digest,
        )],
    )
    session.add(deployment)
    session.commit()
    return deployment


def request_undeployment(session: Session, deployment_id: UUID) -> Deployment:
    application_id = session.scalar(
        select(Deployment.application_id).where(Deployment.id == deployment_id)
    )
    if application_id is None:
        raise HTTPException(status_code=404, detail="Deployment not found")

    get_application(session, application_id, lock=True)
    deployment = get_deployment(session, deployment_id)
    if deployment.status in UNDEPLOYMENT_STATUSES:
        return deployment
    if deployment.status not in ACTIVE_DEPLOYMENT_STATUSES:
        raise HTTPException(status_code=409, detail="Deployment has no active undeployment target")

    require_no_active_evaluation(session, application_id)
    deployment.status = DeploymentStatus.UNDEPLOYMENT_REQUESTED
    session.execute(
        update(PipelineRun).where(
            PipelineRun.deployment_id == deployment_id,
            PipelineRun.pipeline_type == PipelineType.DEPLOYMENT,
            PipelineRun.status == PipelineStatus.PENDING,
        ).values(status=PipelineStatus.CANCELLED, completed_at=func.now())
    )
    session.add(PipelineRun(
        deployment_id=deployment.id,
        pipeline_type=PipelineType.UNDEPLOYMENT,
        image_digest=deployment.image_digest,
    ))
    session.commit()
    return deployment
