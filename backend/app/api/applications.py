from uuid import UUID

from fastapi import APIRouter, Response

from app.db.session import DatabaseSession
from app.schemas.applications import ApplicationConfig, ApplicationRead
from app.services import applications

router = APIRouter(prefix="/applications", tags=["applications"])


@router.get("")
def list_applications(session: DatabaseSession) -> list[ApplicationRead]:
    return [applications.serialize_application(record) for record in applications.list_applications(session)]


@router.post("", status_code=201)
def create_application(config: ApplicationConfig, session: DatabaseSession) -> ApplicationRead:
    return applications.serialize_application(applications.create_application(session, config))


@router.get("/{application_id}")
def get_application(application_id: UUID, session: DatabaseSession) -> ApplicationRead:
    return applications.serialize_application(applications.get_application(session, application_id))


@router.put("/{application_id}")
def update_application(
    application_id: UUID, config: ApplicationConfig, session: DatabaseSession,
) -> ApplicationRead:
    return applications.serialize_application(applications.update_application(session, application_id, config))


@router.delete("/{application_id}", status_code=204)
def delete_application(application_id: UUID, session: DatabaseSession) -> Response:
    applications.delete_application(session, application_id)
    return Response(status_code=204)


class YAMLResponse(Response):
    media_type = "application/yaml"


@router.get("/{application_id}/config", response_class=YAMLResponse)
def get_configuration(application_id: UUID, session: DatabaseSession) -> Response:
    application = applications.get_application(session, application_id)
    return YAMLResponse(
        applications.configuration_yaml(application),
        headers={"Content-Disposition": 'attachment; filename="cloudfusion.yaml"'},
    )
