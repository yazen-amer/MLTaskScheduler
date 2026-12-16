from uuid import uuid4

import pytest

from mlscheduler.cluster import claim_assignments, complete_job, dispatch, register_worker
from mlscheduler.db import make_session_factory
from mlscheduler.models import Job, JobStatus, Worker
from mlscheduler.schemas import Completion, InferenceJob, WorkerRegistration
from mlscheduler.service import submit_job

TOKEN = {"X-Cluster-Token": "local-development-cluster-token"}


def registration(**changes):
    return {
        "id": str(uuid4()),
        "name": "test-worker",
        "cpu": 2,
        "memory_mb": 1024,
        "max_jobs": 2,
        **changes,
    }


def result(kind="inference"):
    return {
        "workload": kind,
        "device": "cpu",
        "hostname": "test-worker",
        "pid": 42,
        "torch_version": "test",
        "duration_seconds": 0.1,
        "execution_started_unix": 10.0,
        "execution_finished_unix": 10.1,
        "checksum": 1.0,
    }


def test_worker_registration_auth_and_resource_reporting(client):
    body = registration()
    assert client.post("/internal/workers", json=body).status_code == 401
    for _ in range(2):
        assert client.post("/internal/workers", json=body, headers=TOKEN).status_code == 200
    assert len(client.get("/v1/workers").json()) == 1
    assert (
        client.post("/internal/workers", json={**body, "cpu": 1}, headers=TOKEN).status_code == 409
    )
    root = f"/internal/workers/{body['id']}"
    report = client.post(root + "/resources", json={"rss_mb": 256}, headers=TOKEN).json()
    assert report["reported_rss_mb"] == 256 and report["last_report_at"] is not None
    assert client.post(root + "/drain", headers=TOKEN).json()["accepting"] is False
    assert client.post(f"/internal/workers/{uuid4()}/claim", headers=TOKEN).status_code == 404


def test_dispatch_claim_and_idempotent_completion(client):
    worker = registration()
    client.post("/internal/workers", json=worker, headers=TOKEN)
    jobs = [client.post("/v1/jobs", json={"kind": "inference"}).json() for _ in range(3)]
    dispatch_result = client.post("/internal/dispatch", headers=TOKEN).json()
    assert dispatch_result["assigned"] == 2
    assert dispatch_result["elapsed_ms"] >= 0
    assert client.get(f"/v1/jobs/{jobs[0]['id']}").json()["status"] == "assigned"
    root = f"/internal/workers/{worker['id']}"
    assignments = client.post(root + "/claim", headers=TOKEN).json()
    assert len(assignments) == 2 and all(j["status"] == "running" for j in assignments)
    assert client.post(root + "/claim", headers=TOKEN).json() == assignments
    dispatch_result = client.post("/internal/dispatch", headers=TOKEN).json()
    assert dispatch_result["assigned"] == 0
    assert dispatch_result["elapsed_ms"] >= 0
    job = assignments[0]
    path = root + f"/jobs/{job['id']}/complete"
    body = {"assignment_token": job["assignment_token"], "outcome": "succeeded", "result": result()}
    bad = {**body, "assignment_token": str(uuid4())}
    assert client.post(path, json=bad, headers=TOKEN).status_code == 409
    response = client.post(path, json=body, headers=TOKEN)
    assert response.status_code == 200
    assert response.json()["status"] == "succeeded"
    assert response.json()["finished_at"] is not None
    assert client.post(path, json=body, headers=TOKEN).json() == response.json()
    changed = {**body, "outcome": "failed", "result": None, "error": "different outcome"}
    assert client.post(path, json=changed, headers=TOKEN).status_code == 409
    worker = client.get("/v1/workers").json()[0]
    assert (worker["reserved_jobs"], worker["reserved_cpu"], worker["reserved_memory_mb"]) == (
        1,
        1,
        512,
    )
    dispatch_result = client.post("/internal/dispatch", headers=TOKEN).json()
    assert dispatch_result["assigned"] == 1
    assert dispatch_result["elapsed_ms"] >= 0


def test_unschedulable_gpu_and_drained_worker(client):
    worker = registration()
    client.post("/internal/workers", json=worker, headers=TOKEN)
    gpu_job = client.post("/v1/jobs", json={"kind": "inference", "resources": {"gpu": 1}}).json()
    dispatch_result = client.post("/internal/dispatch", headers=TOKEN).json()
    assert dispatch_result["assigned"] == 0
    assert dispatch_result["elapsed_ms"] >= 0
    assert client.get(f"/v1/jobs/{gpu_job['id']}").json()["status"] == "queued"
    client.post(f"/internal/workers/{worker['id']}/drain", headers=TOKEN)
    client.post("/v1/jobs", json={"kind": "inference"})
    dispatch_result = client.post("/internal/dispatch", headers=TOKEN).json()
    assert dispatch_result["assigned"] == 0
    assert dispatch_result["elapsed_ms"] >= 0


def test_failure_releases_capacity_and_wrong_owner_rejected(client):
    workers = [registration() for _ in range(2)]
    for worker in workers:
        client.post("/internal/workers", json=worker, headers=TOKEN)
    job = client.post("/v1/jobs", json={"kind": "training"}).json()
    client.post("/internal/dispatch", headers=TOKEN)
    assigned = client.get(f"/v1/jobs/{job['id']}").json()
    owner = assigned["worker_id"]
    other = next(w["id"] for w in workers if w["id"] != owner)
    root = f"/internal/workers/{owner}"
    active = client.post(root + "/claim", headers=TOKEN).json()[0]
    body = {
        "assignment_token": active["assignment_token"],
        "outcome": "failed",
        "error": "test error",
    }
    assert (
        client.post(
            f"/internal/workers/{other}/jobs/{job['id']}/complete", json=body, headers=TOKEN
        ).status_code
        == 409
    )
    assert (
        client.post(root + f"/jobs/{job['id']}/complete", json=body, headers=TOKEN).json()["status"]
        == "failed"
    )
    assert all(w["reserved_jobs"] == 0 for w in client.get("/v1/workers").json())


@pytest.mark.parametrize(
    "completion",
    [
        {"outcome": "succeeded"},
        {"outcome": "failed"},
        {"outcome": "failed", "error": "bad", "result": result()},
    ],
)
def test_invalid_completions(client, completion):
    response = client.post(
        f"/internal/workers/{uuid4()}/jobs/{uuid4()}/complete",
        json={"assignment_token": str(uuid4()), **completion},
        headers=TOKEN,
    )
    assert response.status_code == 422


@pytest.mark.postgres
def test_concurrent_dispatch_and_completion_conserve_capacity(postgres_engine):
    from concurrent.futures import ThreadPoolExecutor

    from sqlalchemy import select

    factory = make_session_factory(postgres_engine)
    with factory() as session:
        worker = register_worker(session, WorkerRegistration(**registration()))
        worker_id = worker.id
        for _ in range(12):
            submit_job(session, InferenceJob(kind="inference"))

    def place(_):
        with factory() as session:
            return dispatch(session)

    with ThreadPoolExecutor(max_workers=6) as pool:
        assert sum(pool.map(place, range(12))) == 2
    with factory() as session:
        assignments = claim_assignments(session, worker_id)
        job_id, token = assignments[0].id, assignments[0].assignment_token
        assert len(assignments) == 2

    def finish(_):
        with factory() as session:
            return complete_job(
                session,
                worker_id,
                job_id,
                Completion(assignment_token=token, outcome="succeeded", result=result()),
            ).status

    with ThreadPoolExecutor(max_workers=6) as pool:
        assert list(pool.map(finish, range(12))) == [JobStatus.SUCCEEDED] * 12
    with factory() as session:
        worker = session.get(Worker, worker_id)
        active = list(
            session.scalars(
                select(Job).where(Job.status.in_([JobStatus.ASSIGNED, JobStatus.RUNNING]))
            )
        )
        assert worker.reserved_jobs == len(active) == 1
        assert worker.reserved_cpu == sum(j.cpu for j in active)
        assert worker.reserved_memory_mb == sum(j.memory_mb for j in active)


@pytest.mark.postgres
def test_phase_one_rows_survive_upgrade(postgres_engine, monkeypatch):
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import text

    monkeypatch.setenv(
        "MLS_DATABASE_URL", postgres_engine.url.render_as_string(hide_password=False)
    )
    command.downgrade(Config("alembic.ini"), "0001")
    job_id = uuid4()
    with postgres_engine.begin() as connection:
        connection.execute(
            text("""INSERT INTO jobs
          (id, kind, status, parameters, cpu, memory_mb, gpu, priority,
           created_at, updated_at, version)
          VALUES (:id, 'inference', 'queued', '{}', 1, 512, 0, 0, now(), now(), 1)"""),
            {"id": job_id},
        )
    command.upgrade(Config("alembic.ini"), "head")
    with make_session_factory(postgres_engine)() as session:
        job = session.get(Job, job_id)
        assert job.status == JobStatus.QUEUED and job.worker_id is None
