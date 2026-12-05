from uuid import UUID

from fastapi import APIRouter

from app.db.session import DatabaseSession
from app.schemas.operations import Dashboard, PipelineRunRead
from app.services import observability

router = APIRouter()


@router.get("/dashboard", tags=["dashboard"], response_model=Dashboard)
def get_dashboard(session: DatabaseSession):
    return observability.dashboard(session)


@router.get("/pipeline-runs", tags=["pipeline runs"], response_model=list[PipelineRunRead])
def list_pipeline_runs(session: DatabaseSession):
    return observability.list_pipeline_runs(session)


@router.get("/pipeline-runs/{pipeline_run_id}", tags=["pipeline runs"], response_model=PipelineRunRead)
def get_pipeline_run(pipeline_run_id: UUID, session: DatabaseSession):
    return observability.get_pipeline_run(session, pipeline_run_id)
