from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.models.entities import Application, Deployment, Evaluation, PipelineRun
from app.models.status import DeploymentStatus, EvaluationStatus
from app.schemas.operations import Counts, Dashboard, StatusCounts


def list_pipeline_runs(session: Session) -> list[PipelineRun]:
    query = select(PipelineRun).options(selectinload(PipelineRun.evaluation), selectinload(PipelineRun.deployment))
    query = query.order_by(PipelineRun.created_at.desc(), PipelineRun.id)
    return list(session.scalars(query))


def get_pipeline_run(session: Session, pipeline_run_id: UUID) -> PipelineRun:
    pipeline_run = session.get(PipelineRun, pipeline_run_id)
    if pipeline_run is None:
        raise HTTPException(status_code=404, detail="Pipeline run not found")
    return pipeline_run


def dashboard(session: Session) -> Dashboard:
    applications = session.scalar(select(func.count()).select_from(Application))

    evaluations = dict.fromkeys(EvaluationStatus, 0)
    evaluation_counts = select(Evaluation.status, func.count()).group_by(Evaluation.status)
    evaluations.update({status: count for status, count in session.execute(evaluation_counts)})

    deployments = dict.fromkeys(DeploymentStatus, 0)
    deployment_counts = select(Deployment.status, func.count()).group_by(Deployment.status)
    deployments.update({status: count for status, count in session.execute(deployment_counts)})

    return Dashboard(
        applications=Counts(total=applications),
        evaluations=StatusCounts(total=sum(evaluations.values()), by_status=evaluations),
        deployments=StatusCounts(total=sum(deployments.values()), by_status=deployments),
    )
