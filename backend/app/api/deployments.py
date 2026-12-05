from uuid import UUID

from fastapi import APIRouter

from app.db.session import DatabaseSession
from app.schemas.operations import DeploymentCreate, DeploymentRead
from app.services import deployments

router = APIRouter(prefix="/deployments", tags=["deployments"])


@router.post("", status_code=201, response_model=DeploymentRead)
def create_deployment(request: DeploymentCreate, session: DatabaseSession):
    return deployments.create_deployment(session, request)


@router.get("", response_model=list[DeploymentRead])
def list_deployments(session: DatabaseSession):
    return deployments.list_deployments(session)


@router.get("/{deployment_id}", response_model=DeploymentRead)
def get_deployment(deployment_id: UUID, session: DatabaseSession):
    return deployments.get_deployment(session, deployment_id)


@router.delete("/{deployment_id}", status_code=202, response_model=DeploymentRead)
def request_undeployment(deployment_id: UUID, session: DatabaseSession):
    return deployments.request_undeployment(session, deployment_id)
