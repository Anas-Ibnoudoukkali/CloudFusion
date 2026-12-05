from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.entities import Deployment, Evaluation
from app.models.status import ACTIVE_EVALUATION_STATUSES, DeploymentStatus


def require_no_active_evaluation(session: Session, application_id: UUID) -> None:
    existing = session.scalar(select(Evaluation.id).where(
        Evaluation.application_id == application_id,
        Evaluation.status.in_(ACTIVE_EVALUATION_STATUSES),
    ).limit(1))
    if existing is not None:
        raise HTTPException(status_code=409, detail="Application already has an active evaluation")


def require_no_deployment_in_statuses(
    session: Session, application_id: UUID, statuses: tuple[DeploymentStatus, ...],
) -> None:
    existing = session.scalar(select(Deployment.id).where(
        Deployment.application_id == application_id,
        Deployment.status.in_(statuses),
    ).limit(1))
    if existing is not None:
        raise HTTPException(status_code=409, detail="Application has a conflicting deployment")
