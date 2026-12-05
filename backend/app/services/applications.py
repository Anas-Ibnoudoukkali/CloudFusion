from uuid import UUID

import yaml
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.entities import Application, Deployment, Evaluation
from app.schemas.applications import ApplicationConfig, ApplicationRead

APPLICATION_COLUMNS = {"name", "repository_url", "branch"}


def list_applications(session: Session) -> list[Application]:
    query = select(Application).order_by(Application.created_at, Application.id)
    return list(session.scalars(query))


def get_application(session: Session, application_id: UUID, *, lock: bool = False) -> Application:
    application = session.get(Application, application_id, with_for_update=lock)
    if application is None:
        raise HTTPException(status_code=404, detail="Application not found")
    return application


def read_configuration(application: Application) -> ApplicationConfig:
    return ApplicationConfig.model_validate({
        **application.configuration,
        "name": application.name,
        "repository_url": application.repository_url,
        "branch": application.branch,
    })


def serialize_application(application: Application) -> ApplicationRead:
    return ApplicationRead(
        **read_configuration(application).model_dump(),
        id=application.id,
        created_at=application.created_at,
        updated_at=application.updated_at,
    )


def apply_configuration(application: Application, config: ApplicationConfig) -> None:
    application.name = config.name
    application.repository_url = config.repository_url
    application.branch = config.branch
    application.configuration = config.model_dump(mode="json", exclude=APPLICATION_COLUMNS)


def create_application(session: Session, config: ApplicationConfig) -> Application:
    application = Application()
    apply_configuration(application, config)
    session.add(application)
    session.commit()
    return application


def update_application(session: Session, application_id: UUID, config: ApplicationConfig) -> Application:
    application = get_application(session, application_id, lock=True)
    apply_configuration(application, config)
    session.commit()
    return application


def delete_application(session: Session, application_id: UUID) -> None:
    application = get_application(session, application_id, lock=True)
    evaluation = session.scalar(select(Evaluation.id).where(
        Evaluation.application_id == application_id,
    ).limit(1))
    deployment = session.scalar(select(Deployment.id).where(
        Deployment.application_id == application_id,
    ).limit(1))
    if evaluation is not None or deployment is not None:
        raise HTTPException(
            status_code=409,
            detail="Application has evaluation or deployment history",
        )
    session.delete(application)
    session.commit()


def configuration_yaml(application: Application) -> str:
    return yaml.safe_dump({
        "apiVersion": "cloudfusion.io/v1",
        "kind": "Application",
        "spec": read_configuration(application).model_dump(mode="json"),
    }, sort_keys=False)
