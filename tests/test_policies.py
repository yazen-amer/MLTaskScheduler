from uuid import UUID

import pytest
from sqlalchemy import select

from mlscheduler.cluster import dispatch, register_worker
from mlscheduler.db import make_session_factory
from mlscheduler.models import Job, JobStatus, SchedulerState, Worker
from mlscheduler.policies import Capacity, Request, Strategy, choose_worker
from mlscheduler.schemas import InferenceJob, Resources, WorkerRegistration
from mlscheduler.service import submit_job


def capacity(number, cpu=2, memory=1024, **changes):
    return Capacity(UUID(int=number), cpu, memory, 4, **changes)


@pytest.mark.parametrize("strategy", list(Strategy))
def test_policies_respect_every_resource_and_drained_nodes(strategy):
    workers = [
        capacity(1, accepting=False),
        capacity(2, reserved_cpu=2),
        capacity(3, reserved_memory_mb=1024),
        capacity(4, reserved_jobs=4),
        capacity(5),
    ]
    assert choose_worker(Request(1, 512), workers, strategy).id == UUID(int=5)
    assert choose_worker(Request(1, 512, 1), workers, strategy) is None
    assert choose_worker(Request(3, 512), workers, strategy) is None
    assert choose_worker(Request(1, 512), [], strategy) is None


def test_best_fit_preserves_large_node_for_large_request():
    large, small = capacity(1, 4, 2048), capacity(2, 1, 512)
    assert choose_worker(Request(1, 512), [large, small], Strategy.FIFO) == large
    assert choose_worker(Request(1, 512), [large, small], Strategy.RESOURCE_AWARE) == small


def test_round_robin_wraps_and_handles_missing_cursor():
    workers = [capacity(2), capacity(4)]
    assert choose_worker(Request(1, 512), workers, Strategy.ROUND_ROBIN).id == UUID(int=2)
    assert choose_worker(Request(1, 512), workers, Strategy.ROUND_ROBIN, UUID(int=2)).id == UUID(
        int=4
    )
    assert choose_worker(Request(1, 512), workers, Strategy.ROUND_ROBIN, UUID(int=4)).id == UUID(
        int=2
    )
    assert choose_worker(Request(1, 512), workers, Strategy.ROUND_ROBIN, UUID(int=3)).id == UUID(
        int=4
    )


def add_worker(session, number, cpu=2, memory=1024, max_jobs=2):
    return register_worker(
        session,
        WorkerRegistration(
            id=UUID(int=number),
            name=f"worker-{number}",
            cpu=cpu,
            memory_mb=memory,
            max_jobs=max_jobs,
        ),
    )


@pytest.mark.parametrize("strategy", list(Strategy))
def test_priority_backfill_and_infeasible_window(factory, strategy):
    with factory() as session:
        add_worker(session, 1, cpu=1, memory=512, max_jobs=1)
        for _ in range(70):
            submit_job(
                session,
                InferenceJob(
                    kind="inference", priority=100, resources=Resources(cpu=64, memory_mb=512)
                ),
            )
        low = submit_job(session, InferenceJob(kind="inference", priority=0)).id
        high = submit_job(session, InferenceJob(kind="inference", priority=99)).id
        assert dispatch(session, strategy) == 1
        session.expire_all()
        assert session.get(Job, high).status == JobStatus.ASSIGNED
        assert session.get(Job, low).status == JobStatus.QUEUED


def test_round_robin_cursor_survives_new_database_session(factory):
    with factory() as session:
        add_worker(session, 1)
        add_worker(session, 2)
        first = submit_job(session, InferenceJob(kind="inference")).id
        dispatch(session, Strategy.ROUND_ROBIN)
        assert session.get(Job, first).worker_id == UUID(int=1)
    with factory() as session:
        second = submit_job(session, InferenceJob(kind="inference")).id
        dispatch(session, Strategy.ROUND_ROBIN)
        assert session.get(Job, second).worker_id == UUID(int=2)
        assert session.get(SchedulerState, 1).last_worker_id == UUID(int=2)


@pytest.mark.parametrize("strategy", list(Strategy))
def test_heterogeneous_placement_and_equal_priority_fifo(factory, strategy):
    with factory() as session:
        add_worker(session, 1, cpu=4, memory=2048)
        add_worker(session, 2, cpu=1, memory=512)
        first = submit_job(session, InferenceJob(kind="inference", priority=10)).id
        large = submit_job(
            session,
            InferenceJob(kind="inference", priority=10, resources=Resources(cpu=4, memory_mb=2048)),
        ).id
        assert dispatch(session, strategy) == (2 if strategy == Strategy.RESOURCE_AWARE else 1)
        session.expire_all()
        assert session.get(Job, first).status == JobStatus.ASSIGNED
        assert session.get(Job, large).status == (
            JobStatus.ASSIGNED if strategy == Strategy.RESOURCE_AWARE else JobStatus.QUEUED
        )


@pytest.mark.postgres
@pytest.mark.parametrize("strategy", list(Strategy))
def test_concurrent_submissions_and_dispatch_never_overbook(postgres_engine, strategy):
    from concurrent.futures import ThreadPoolExecutor

    factory = make_session_factory(postgres_engine)
    with factory() as session:
        add_worker(session, 1)
        add_worker(session, 2, cpu=1, memory=512)

    def submit_and_place(i):
        with factory() as session:
            job_id = submit_job(session, InferenceJob(kind="inference", priority=i % 3)).id
            dispatch(session, strategy)
            return job_id

    with ThreadPoolExecutor(max_workers=8) as pool:
        ids = list(pool.map(submit_and_place, range(24)))
    with factory() as session:
        assert len(set(ids)) == 24
        jobs = list(session.scalars(select(Job)))
        assert sum(j.status == JobStatus.ASSIGNED for j in jobs) == 3
        for worker in session.scalars(select(Worker)):
            assigned = [j for j in jobs if j.worker_id == worker.id]
            assert worker.reserved_jobs == len(assigned) <= worker.max_jobs
            assert worker.reserved_cpu == sum(j.cpu for j in assigned) <= worker.cpu
            assert (
                worker.reserved_memory_mb == sum(j.memory_mb for j in assigned) <= worker.memory_mb
            )


def test_strategy_configuration_rejects_typos_and_reports_contract(client):
    from pydantic import ValidationError

    from mlscheduler.config import Settings

    with pytest.raises(ValidationError):
        Settings(scheduling_strategy="roundrobn")
    assert client.get("/v1/scheduling").json() == {
        "strategy": "fifo",
        "queue_order": "priority_desc_then_fifo",
        "backfill": True,
        "batch_size": 64,
    }
