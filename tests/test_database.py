import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.exc import StaleDataError

from mlscheduler.db import Base, make_session_factory
from mlscheduler.models import JobStatus
from mlscheduler.schemas import InferenceJob
from mlscheduler.service import cancel_job, get_job, submit_job


def assert_schema_matches(engine):
    with engine.connect() as connection:
        assert compare_metadata(MigrationContext.configure(connection), Base.metadata) == []


def test_schema_and_migration_roundtrip(engine):
    assert_schema_matches(engine)
    command.downgrade(Config("alembic.ini"), "base")
    assert "jobs" not in inspect(engine).get_table_names()
    command.upgrade(Config("alembic.ini"), "head")
    assert_schema_matches(engine)


def test_stale_orm_update_cannot_overwrite_cancel(factory):
    with factory() as setup:
        job_id = submit_job(setup, InferenceJob(kind="inference")).id
    with factory() as stale, factory() as other:
        old_job = get_job(stale, job_id)
        # End read transaction to avoid holding a SQLite snapshot/lock.
        stale.commit()
        cancel_job(other, job_id)
        old_job.status = JobStatus.RUNNING
        with pytest.raises(StaleDataError):
            stale.commit()
        stale.rollback()
        assert get_job(stale, job_id).status == JobStatus.CANCELLED


def test_database_rejects_invalid_resources(factory):
    with factory() as session:
        job = submit_job(session, InferenceJob(kind="inference"))
        with pytest.raises(IntegrityError):
            session.execute(text("UPDATE jobs SET cpu = 0 WHERE id = :id"), {"id": job.id.hex})
            session.commit()
        session.rollback()


@pytest.mark.postgres
def test_postgres_migrations_and_concurrent_cancel(postgres_engine):
    from concurrent.futures import ThreadPoolExecutor

    factory = make_session_factory(postgres_engine)
    assert_schema_matches(postgres_engine)
    with factory() as session:
        job_id = submit_job(session, InferenceJob(kind="inference")).id

    def cancel(_):
        with factory() as session:
            job = cancel_job(session, job_id)
            return job.status, job.version

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(cancel, range(16)))
    assert results == [(JobStatus.CANCELLED, 2)] * 16


@pytest.mark.postgres
def test_postgres_stale_update(postgres_engine):
    test_stale_orm_update_cannot_overwrite_cancel(make_session_factory(postgres_engine))
