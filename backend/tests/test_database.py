from unittest.mock import Mock

from alembic import command
from sqlalchemy import inspect, text
from sqlalchemy.exc import OperationalError

from app.db import session as database
from app.db.session import get_session
from app.main import app
from conftest import migration_config

TABLES = {"applications", "evaluations", "evaluation_results", "deployments", "pipeline_runs"}


def test_database_health(client, test_engine):
    assert client.get("/api/v1/health/db").json() == {"status": "ok"}
    assert test_engine.pool.checkedout() == 0


def test_database_health_hides_connection_errors(client):
    previous_override = app.dependency_overrides[get_session]
    broken = Mock()
    broken.execute.side_effect = OperationalError("SELECT 1", {}, Exception("private detail"))
    app.dependency_overrides[get_session] = lambda: broken
    try:
        response = client.get("/api/v1/health/db")
        assert response.status_code == 503
        assert response.json() == {"detail": "Database unavailable"}
    finally:
        app.dependency_overrides[get_session] = previous_override


def test_session_dependency_releases_connection(test_engine, db_sessions, monkeypatch):
    monkeypatch.setattr(database, "SessionLocal", db_sessions)
    dependency = get_session()
    session = next(dependency)
    assert session.scalar(text("SELECT 1")) == 1
    assert test_engine.pool.checkedout() == 1
    dependency.close()
    assert test_engine.pool.checkedout() == 0


def test_migrations_round_trip(test_engine):
    with test_engine.connect() as connection:
        assert set(inspect(connection).get_table_names()) == TABLES | {"alembic_version"}
        connection.rollback()
        config = migration_config(connection)
        command.downgrade(config, "base")
        assert not TABLES.intersection(inspect(connection).get_table_names())
        connection.rollback()
        command.upgrade(config, "head")
        command.check(config)
