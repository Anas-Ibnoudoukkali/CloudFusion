from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.db.session import get_session
from app.main import app


def migration_config(connection):
    config = Config(Path(__file__).resolve().parents[1] / "alembic.ini")
    config.attributes["connection"] = connection
    return config


@pytest.fixture(scope="session")
def test_engine():
    url = Settings().sqlalchemy_url()
    database = f"cloudfusion_test_{uuid4().hex}"
    admin = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        connection.execute(text(f"CREATE DATABASE {database}"))

    engine = create_engine(url.set(database=database))
    try:
        with engine.connect() as connection:
            command.upgrade(migration_config(connection), "head")
        yield engine
    finally:
        engine.dispose()
        try:
            with admin.connect() as connection:
                connection.execute(text(f"DROP DATABASE {database}"))
        finally:
            admin.dispose()


@pytest.fixture
def db_sessions(test_engine):
    yield sessionmaker(test_engine, class_=Session, expire_on_commit=False)
    with test_engine.begin() as connection:
        connection.execute(text(
            "TRUNCATE pipeline_runs, deployments, evaluation_results, evaluations, applications"
        ))


@pytest.fixture
def client(db_sessions):
    def isolated_session():
        with db_sessions() as session:
            yield session

    app.dependency_overrides[get_session] = isolated_session
    try:
        with TestClient(app) as client:
            yield client
    finally:
        app.dependency_overrides.pop(get_session, None)


@pytest.fixture
def application_payload():
    return {
        "name": "Example API",
        "repository_url": "https://github.com/example/http-api",
        "target_providers": ["AWS", "OCI"],
    }


@pytest.fixture
def registered_application(client, application_payload):
    response = client.post("/api/v1/applications", json=application_payload)
    assert response.status_code == 201, response.text
    return response.json()
