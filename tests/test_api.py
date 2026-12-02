from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from mlscheduler.api import create_app
from mlscheduler.models import Job, JobStatus


def test_submit_read_list_and_cancel(client):
    response = client.post("/v1/jobs", json={"kind": "inference"})
    assert response.status_code == 201
    job = response.json()
    assert job["status"] == "queued"
    assert job["parameters"] == {"batch_size": 32, "iterations": 10, "seed": 0}
    location = response.headers["location"]
    assert client.get(location).json() == job
    assert client.get("/v1/jobs?status=queued").json() == [job]
    cancelled = client.post(location + "/cancel").json()
    assert cancelled["status"] == "cancelled"
    assert cancelled["version"] == 2
    assert client.post(location + "/cancel").json() == cancelled
    assert client.get("/v1/jobs?status=queued").json() == []


def test_training_and_pagination(client):
    for _ in range(3):
        assert client.post("/v1/jobs", json={"kind": "training"}).status_code == 201
    all_jobs = client.get("/v1/jobs").json()
    assert len(all_jobs) == 3
    assert client.get("/v1/jobs?offset=1&limit=1").json() == all_jobs[1:2]


@pytest.mark.parametrize(
    "body",
    [
        {"kind": "shell"},
        {"kind": "inference", "parameters": {"epochs": 2}},
        {"kind": "training", "parameters": {"epochs": 0}},
        {"kind": "inference", "parameters": {"batch_size": 1025}},
        {"kind": "inference", "resources": {"cpu": 0}},
        {"kind": "inference", "resources": {"cpu": True}},
        {"kind": "inference", "resources": {"memory_mb": 63}},
        {"kind": "inference", "priority": 101},
        {"kind": "inference", "priority": "2"},
        {"kind": "inference", "command": "arbitrary code"},
    ],
)
def test_reject_invalid_submission(client, body):
    assert client.post("/v1/jobs", json=body).status_code == 422
    assert client.get("/v1/jobs").json() == []


def test_missing_invalid_and_pagination_errors(client):
    path = f"/v1/jobs/{uuid4()}"
    assert client.get(path).status_code == 404
    assert client.post(path + "/cancel").status_code == 404
    assert client.get("/v1/jobs/not-a-uuid").status_code == 422
    for query in ("limit=201", "limit=0", "offset=-1", "status=unknown"):
        assert client.get("/v1/jobs?" + query).status_code == 422


@pytest.mark.parametrize("status", [JobStatus.RUNNING, JobStatus.SUCCEEDED, JobStatus.FAILED])
def test_cancel_rejects_other_states(client, factory, status):
    job = client.post("/v1/jobs", json={"kind": "inference"}).json()
    from uuid import UUID

    with factory() as session:
        row = session.get(Job, UUID(job["id"]))
        row.status = status
        session.commit()
    assert client.post(f"/v1/jobs/{job['id']}/cancel").status_code == 409
    assert client.get(f"/v1/jobs/{job['id']}").json()["status"] == status


def test_persists_between_app_instances(factory):
    with TestClient(create_app(session_factory=factory)) as first:
        job = first.post("/v1/jobs", json={"kind": "training"}).json()
    with TestClient(create_app(session_factory=factory)) as second:
        assert second.get(f"/v1/jobs/{job['id']}").json() == job


def test_health(client):
    assert client.get("/health/live").status_code == 200
    assert client.get("/health/ready").status_code == 200


def test_readiness_detects_missing_schema(tmp_path):
    from sqlalchemy import create_engine

    from mlscheduler.db import make_session_factory

    engine = create_engine(f"sqlite:///{tmp_path / 'empty.db'}")
    try:
        with TestClient(create_app(session_factory=make_session_factory(engine))) as client:
            assert client.get("/health/live").status_code == 200
            response = client.get("/health/ready")
            assert response.status_code == 503
            assert response.json() == {"detail": "Database not ready"}
    finally:
        engine.dispose()
