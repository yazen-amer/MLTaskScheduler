from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import event, func, insert, select
from sqlalchemy.exc import DBAPIError

from mlscheduler.clock import database_now
from mlscheduler.cluster import claim_assignments, dispatch, register_worker
from mlscheduler.db import make_session_factory
from mlscheduler.models import Attempt, Job, Worker
from mlscheduler.recovery import recover
from mlscheduler.schemas import InferenceJob, WorkerRegistration
from mlscheduler.service import submit_job


def test_recovery_read_count_does_not_grow_per_idle_worker(factory, engine):
    counts = []
    for size in (8, 64):
        with factory() as session:
            session.query(Worker).delete()
            now = database_now(session)
            session.add_all(
                [
                    Worker(
                        id=uuid4(),
                        name=f"idle-{i}",
                        cpu=1,
                        memory_mb=512,
                        max_jobs=1,
                        expires_at=now + timedelta(hours=1),
                    )
                    for i in range(size)
                ]
            )
            session.commit()
        queries = []

        def record(*args, queries=queries):
            queries.append(args[2])

        event.listen(engine, "before_cursor_execute", record)
        try:
            with factory() as session:
                assert recover(session) == 0
        finally:
            event.remove(engine, "before_cursor_execute", record)
        counts.append(len(queries))
    assert counts[0] == counts[1] <= 4


def test_retired_worker_with_owned_work_is_still_reconciled(factory):
    with factory() as session:
        worker = register_worker(
            session,
            WorkerRegistration(id=uuid4(), name="retired", cpu=1, memory_mb=512, max_jobs=1),
        )
        job = submit_job(session, InferenceJob(kind="inference"))
        dispatch(session)
        claim_assignments(session, worker.id)
        token = job.assignment_token
        worker.retired = True
        session.commit()
        assert recover(session) == 1
        assert session.get(Attempt, token).status == "expired"
        assert session.get(Job, job.id).status == "queued"
        assert worker.reserved_cpu == worker.reserved_memory_mb == worker.reserved_jobs == 0


@pytest.mark.postgres
def test_recovery_handles_history_beyond_postgres_parameter_limit(postgres_engine):
    size = 66000
    with postgres_engine.begin() as connection:
        connection.execute(
            insert(Worker),
            [
                {
                    "id": uuid4(),
                    "name": "historical",
                    "cpu": 1,
                    "memory_mb": 64,
                    "max_jobs": 1,
                    "retired": True,
                    "accepting": False,
                }
                for _ in range(size)
            ],
        )
    factory = make_session_factory(postgres_engine)
    with factory() as session:
        try:
            assert recover(session) == 0
        except DBAPIError as error:
            raise AssertionError(
                f"Recovery snapshot exceeded driver bind limit: {error.orig}"
            ) from None
        assert session.scalar(select(func.count()).select_from(Worker)) == size
