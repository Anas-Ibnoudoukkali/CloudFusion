from uuid import UUID

from fastapi import APIRouter, Request

from app.db.session import DatabaseSession
from app.schemas.operations import EvaluationCreate, EvaluationRead, EvaluationReport
from app.services import evaluations

router = APIRouter(prefix="/evaluations", tags=["evaluations"])


@router.post("", status_code=201, response_model=EvaluationRead)
def create_evaluation(request: EvaluationCreate, session: DatabaseSession, http_request: Request):
    settings = http_request.app.state.settings
    return evaluations.create_evaluation(
        session, request,
        jenkins_workflow_timeout=settings.jenkins_workflow_timeout if settings.jenkins_enabled else None,
        cloud_enabled=settings.jenkins_cloud_enabled,
    )


@router.get("", response_model=list[EvaluationRead])
def list_evaluations(session: DatabaseSession):
    return evaluations.list_evaluations(session)


@router.get("/{evaluation_id}", response_model=EvaluationRead)
def get_evaluation(evaluation_id: UUID, session: DatabaseSession):
    return evaluations.get_evaluation(session, evaluation_id)


@router.get("/{evaluation_id}/report", response_model=EvaluationReport)
def get_evaluation_report(evaluation_id: UUID, session: DatabaseSession):
    return evaluations.get_evaluation(session, evaluation_id)
