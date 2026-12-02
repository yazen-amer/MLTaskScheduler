import os
import uuid

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from mlscheduler.api import create_app
from mlscheduler.db import make_session_factory


def migrate(monkeypatch, url, revision="head"):
    monkeypatch.setenv("MLS_DATABASE_URL", str(url))
    command.upgrade(Config("alembic.ini"), revision)


@pytest.fixture
def engine(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'test.db'}"
    migrate(monkeypatch, url)
    engine = create_engine(url, connect_args={"check_same_thread": False})
    yield engine
    engine.dispose()


@pytest.fixture
def factory(engine):
    return make_session_factory(engine)


@pytest.fixture
def client(factory):
    with TestClient(create_app(session_factory=factory)) as client:
        yield client


@pytest.fixture
def postgres_engine(monkeypatch):
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set TEST_DATABASE_URL to run PostgreSQL integration tests")
    admin = create_engine(url)
    schema = "test_" + uuid.uuid4().hex
    with admin.begin() as connection:
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))
    isolated_url = admin.url.update_query_dict({"options": f"-csearch_path={schema}"})
    engine = create_engine(isolated_url)
    try:
        migrate(monkeypatch, isolated_url.render_as_string(hide_password=False))
        yield engine
    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        admin.dispose()
