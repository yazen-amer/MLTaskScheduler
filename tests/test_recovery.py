from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select

from mlscheduler.clock import database_now
from mlscheduler.cluster import (
    claim_assignments,
    complete_job,
    dispatch,
    heartbeat,
    register_worker,
)
from mlscheduler.config import Settings
from mlscheduler.db import make_session_factory
from mlscheduler.errors import TransitionConflict
from mlscheduler.models import Attempt, Job, JobStatus, Worker
from mlscheduler.recovery import recover
from mlscheduler.schemas import Completion, Heartbeat, InferenceJob, WorkerRegistration
from mlscheduler.service import submit_job

TOKEN = {"X-Cluster-Token": "local-development-cluster-token"}
FAST = Settings(retry_backoff_seconds=0)


def setup_attempt(factory, max_attempts=3):
    with factory() as session:
        worker = register_worker(
            session,
            WorkerRegistration(id=uuid4(), name="fault-worker", cpu=2, memory_mb=1024, max_jobs=2),
        )
        job = submit_job(session, InferenceJob(kind="inference", max_attempts=max_attempts))
        dispatch(session)
        claim_assignments(session, worker.id)
        return worker.id, job.id, job.assignment_token


def expire(factory, worker_id=None, token=None):
    with factory() as session:
        past = database_now(session) - timedelta(seconds=1)
        if worker_id:
            session.get(Worker, worker_id).expires_at = past
        if token:
            session.get(Attempt, token).lease_expires_at = past
        session.commit()


def test_idempotency_normalizes_defaults_and_rejects_different_request(client):
    headers = {"Idempotency-Key": "request-1"}
    first = client.post("/v1/jobs", json={"kind": "inference"}, headers=headers)
    second = client.post("/v1/jobs", json={"kind": "inference", "priority": 0}, headers=headers)
    assert first.status_code == second.status_code == 201
    assert first.json() == second.json()
    assert client.post("/v1/jobs", json={"kind": "training"}, headers=headers).status_code == 409
    assert len(client.get("/v1/jobs").json()) == 1
    assert (
        client.post(
            "/v1/jobs", json={"kind": "inference"}, headers={"Idempotency-Key": "bad key"}
        ).status_code
        == 422
    )


def test_heartbeat_sequence_and_expired_lease_cannot_be_revived(factory):
    worker_id, job_id, token = setup_attempt(factory)
    body = Heartbeat(sequence=1, active_tokens=[token], rss_mb=100)
    with factory() as session:
        reply = heartbeat(session, worker_id, body)
        assert reply["owned_tokens"] == [str(token)]
        with pytest.raises(TransitionConflict):
            heartbeat(session, worker_id, body)
        session.rollback()
    expire(factory, token=token)
    with factory() as session:
        reply = heartbeat(session, worker_id, body.model_copy(update={"sequence": 2}))
        assert reply["owned_tokens"] == []
        assert recover(session, FAST) == 1
        assert session.get(Job, job_id).status == JobStatus.QUEUED
        assert session.get(Worker, worker_id).retired


def test_worker_expiry_retries_on_new_incarnation_and_fences_late_report(factory):
    worker_id, job_id, token = setup_attempt(factory)
    expire(factory, worker_id=worker_id)
    with factory() as session:
        assert recover(session, FAST) == 1
        assert recover(session, FAST) == 0
        old = session.get(Worker, worker_id)
        assert old.retired and not old.accepting
        assert (old.reserved_jobs, old.reserved_cpu, old.reserved_memory_mb) == (0, 0, 0)
        replacement = register_worker(
            session,
            WorkerRegistration(id=uuid4(), name="replacement", cpu=2, memory_mb=1024, max_jobs=2),
        )
        assert dispatch(session, settings=FAST) == 1
        current = session.get(Job, job_id)
        assert current.worker_id == replacement.id and current.assignment_token != token
        assert current.attempt_count == 2
        with pytest.raises(TransitionConflict):
            complete_job(
                session,
                worker_id,
                job_id,
                Completion(
                    assignment_token=token, outcome="failed", error="late result", retryable=True
                ),
            )
        session.rollback()
        attempts = list(
            session.scalars(
                select(Attempt).where(Attempt.job_id == job_id).order_by(Attempt.number)
            )
        )
        assert [a.status for a in attempts] == ["expired", "assigned"]


def test_retry_budget_and_backoff(factory):
    worker_id, job_id, token = setup_attempt(factory, max_attempts=2)
    failure = Completion(
        assignment_token=token, outcome="failed", error="transient", retryable=True
    )
    with factory() as session:
        job = complete_job(session, worker_id, job_id, failure, Settings(retry_backoff_seconds=10))
        assert job.status == JobStatus.QUEUED and job.next_eligible_at is not None
        assert dispatch(session) == 0
        # Replayed first-attempt failure must not release another reservation.
        assert complete_job(session, worker_id, job_id, failure).attempt_count == 1
        job.next_eligible_at = database_now(session) - timedelta(seconds=1)
        session.commit()
        assert dispatch(session) == 1
        claim_assignments(session, worker_id)
        job = session.get(Job, job_id)
        complete_job(session, worker_id, job_id, failure)  # Still a harmless durable receipt.
        assert session.get(Worker, worker_id).reserved_jobs == 1
        second = Completion(
            assignment_token=job.assignment_token,
            outcome="failed",
            error="transient again",
            retryable=True,
        )
        assert complete_job(session, worker_id, job_id, second).status == JobStatus.FAILED
        assert dispatch(session) == 0
        assert session.get(Job, job_id).attempt_count == 2


def test_assigned_and_running_cancellation(client):
    body = {"id": str(uuid4()), "name": "cancel-worker", "cpu": 2, "memory_mb": 1024, "max_jobs": 2}
    client.post("/internal/workers", json=body, headers=TOKEN)
    job = client.post("/v1/jobs", json={"kind": "inference"}).json()
    client.post("/internal/dispatch", headers=TOKEN)
    cancelled = client.post(f"/v1/jobs/{job['id']}/cancel").json()
    assert cancelled["status"] == "cancelled"
    assert client.get("/v1/workers").json()[0]["reserved_jobs"] == 0
    running = client.post("/v1/jobs", json={"kind": "training"}).json()
    client.post("/internal/dispatch", headers=TOKEN)
    root = f"/internal/workers/{body['id']}"
    assignment = client.post(root + "/claim", headers=TOKEN).json()[0]
    pending = client.post(f"/v1/jobs/{running['id']}/cancel").json()
    assert pending["status"] == "cancelling"
    assert client.post(f"/v1/jobs/{running['id']}/cancel").json() == pending
    assert client.get("/v1/workers").json()[0]["reserved_jobs"] == 1
    reply = client.post(
        root + "/heartbeat",
        headers=TOKEN,
        json={"sequence": 1, "active_tokens": [assignment["assignment_token"]], "rss_mb": 0},
    ).json()
    assert reply["cancel_tokens"] == [assignment["assignment_token"]]
    path = root + f"/jobs/{running['id']}/complete"
    completion = {"assignment_token": assignment["assignment_token"], "outcome": "cancelled"}
    assert client.post(path, json=completion, headers=TOKEN).json()["status"] == "cancelled"
    assert client.post(path, json=completion, headers=TOKEN).status_code == 200
    assert client.get("/v1/workers").json()[0]["reserved_jobs"] == 0
    history = client.get(f"/v1/jobs/{running['id']}/attempts").json()
    assert [a["status"] for a in history] == ["cancelled"]
    assert "token" not in history[0]


def test_cancellation_survives_worker_loss_without_retry(factory):
    from mlscheduler.service import cancel_job

    worker_id, job_id, _ = setup_attempt(factory)
    with factory() as session:
        assert cancel_job(session, job_id).status == JobStatus.CANCELLING
    expire(factory, worker_id=worker_id)
    with factory() as session:
        recover(session, FAST)
        assert session.get(Job, job_id).status == JobStatus.CANCELLED
        assert session.get(Job, job_id).attempt_count == 1


def test_expired_final_attempt_fails_and_retired_registration_cannot_reactivate(factory):
    worker_id, job_id, _ = setup_attempt(factory, max_attempts=1)
    expire(factory, worker_id=worker_id)
    with factory() as session:
        recover(session, FAST)
        assert session.get(Job, job_id).status == JobStatus.FAILED
        row = register_worker(
            session,
            WorkerRegistration(
                id=worker_id, name="fault-worker", cpu=2, memory_mb=1024, max_jobs=2
            ),
        )
        assert row.retired
        with pytest.raises(TransitionConflict):
            claim_assignments(session, worker_id)


@pytest.mark.postgres
def test_concurrent_idempotency_uses_database_uniqueness(postgres_engine):
    from concurrent.futures import ThreadPoolExecutor

    factory = make_session_factory(postgres_engine)

    def submit(_):
        with factory() as session:
            return submit_job(session, InferenceJob(kind="inference"), "same-key").id

    with ThreadPoolExecutor(max_workers=8) as pool:
        assert len(set(pool.map(submit, range(24)))) == 1
    with factory() as session:
        assert len(list(session.scalars(select(Job)))) == 1


@pytest.mark.postgres
def test_concurrent_recovery_releases_once(postgres_engine):
    from concurrent.futures import ThreadPoolExecutor

    factory = make_session_factory(postgres_engine)
    worker_id, job_id, _ = setup_attempt(factory)
    expire(factory, worker_id=worker_id)

    def reclaim(_):
        with factory() as session:
            return recover(session, FAST)

    with ThreadPoolExecutor(max_workers=8) as pool:
        assert sum(pool.map(reclaim, range(16))) == 1
    with factory() as session:
        assert session.get(Job, job_id).status == JobStatus.QUEUED
        assert session.get(Worker, worker_id).reserved_jobs == 0


def success(token, checksum=1.0):
    return Completion(
        assignment_token=token,
        outcome="succeeded",
        result={
            "workload": "inference",
            "device": "cpu",
            "hostname": "fault-worker",
            "pid": 10,
            "torch_version": "test",
            "duration_seconds": 0.1,
            "execution_started_unix": 1.0,
            "execution_finished_unix": 1.1,
            "checksum": checksum,
        },
    )


def test_late_success_cannot_overwrite_replacement_result(factory):
    old_worker, job_id, old_token = setup_attempt(factory)
    expire(factory, worker_id=old_worker)
    with factory() as session:
        recover(session, FAST)
        new_worker = register_worker(
            session, WorkerRegistration(id=uuid4(), name="new", cpu=2, memory_mb=1024, max_jobs=2)
        )
        dispatch(session, settings=FAST)
        claim_assignments(session, new_worker.id)
        current = session.get(Job, job_id)
        complete_job(session, new_worker.id, job_id, success(current.assignment_token, 2.0))
        version = current.version
        with pytest.raises(TransitionConflict):
            complete_job(session, old_worker, job_id, success(old_token, 99.0))
        session.rollback()
        current = session.get(Job, job_id)
        assert current.result["checksum"] == 2.0 and current.version == version


@pytest.mark.postgres
def test_cancel_and_success_race_has_one_valid_order(postgres_engine):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from mlscheduler.service import cancel_job

    factory = make_session_factory(postgres_engine)
    worker_id, job_id, token = setup_attempt(factory)
    barrier = Barrier(2)

    def race(cancel):
        with factory() as session:
            barrier.wait(timeout=10)
            try:
                if cancel:
                    return cancel_job(session, job_id).status.value
                return complete_job(session, worker_id, job_id, success(token)).status.value
            except TransitionConflict:
                return "conflict"

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(race, (True, False)))
    assert set(results) in ({"succeeded", "conflict"}, {"cancelling", "conflict"})
    with factory() as session:
        job = session.get(Job, job_id)
        assert session.get(Worker, worker_id).reserved_jobs == int(
            job.status == JobStatus.CANCELLING
        )
        if job.status == JobStatus.CANCELLING:
            complete_job(
                session, worker_id, job_id, Completion(assignment_token=token, outcome="cancelled")
            )
            assert session.get(Worker, worker_id).reserved_jobs == 0


@pytest.mark.postgres
def test_completion_waiting_for_lock_uses_current_not_transaction_time(postgres_engine):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from sqlalchemy import text

    factory = make_session_factory(postgres_engine)
    worker_id, job_id, token = setup_attempt(factory)
    with factory() as session:
        session.get(Attempt, token).lease_expires_at = database_now(session) + timedelta(
            seconds=0.4
        )
        session.commit()
    ready = Event()

    def complete():
        with factory() as session:
            session.execute(text("SELECT CURRENT_TIMESTAMP"))  # Start transaction before the wait.
            ready.set()
            with pytest.raises(TransitionConflict):
                complete_job(session, worker_id, job_id, success(token))

    with factory() as blocker, ThreadPoolExecutor(max_workers=1) as pool:
        blocker.execute(select(Worker).where(Worker.id == worker_id).with_for_update())
        future = pool.submit(complete)
        assert ready.wait(timeout=10)
        blocker.execute(text("SELECT pg_sleep(0.8)"))
        blocker.commit()
        future.result(timeout=10)
