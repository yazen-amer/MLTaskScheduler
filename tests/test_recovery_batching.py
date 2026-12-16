from datetime import timedelta
from uuid import uuid4

from sqlalchemy import event

from mlscheduler.clock import database_now
from mlscheduler.cluster import claim_assignments, dispatch, register_worker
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
