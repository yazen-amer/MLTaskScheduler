import asyncio
import json
import logging
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from prometheus_client import generate_latest
from prometheus_client.parser import text_string_to_metric_families
from pydantic import ValidationError
from sqlalchemy.exc import OperationalError

from mlscheduler.api import create_app
from mlscheduler.config import Settings
from mlscheduler.db import make_engine, make_session_factory
from mlscheduler.observability import JsonFormatter, Telemetry


def samples(response):
    assert response.status_code == 200
    return [s for f in text_string_to_metric_families(response.text) for s in f.samples]


def test_metrics_durable_states_and_bounded_route_labels(client):
    job = client.post("/v1/jobs", json={"kind": "inference"}).json()
    for _ in range(3):
        client.get(f"/v1/jobs/{uuid4()}")
        client.get(f"/unknown/{uuid4()}")
    metric_samples = samples(client.get("/metrics"))
    queued = next(
        s for s in metric_samples if s.name == "mlscheduler_jobs" and s.labels["state"] == "queued"
    )
    assert queued.value == 1
    routes = {s.labels["route"] for s in metric_samples if "route" in s.labels}
    assert "/v1/jobs/{job_id}" in routes and "unmatched" in routes
    assert all(job["id"] not in str(s.labels) for s in metric_samples)
    client.post(f"/v1/jobs/{job['id']}/cancel")
    assert (
        next(
            s.value
            for s in samples(client.get("/metrics"))
            if s.name == "mlscheduler_jobs" and s.labels["state"] == "cancelled"
        )
        == 1
    )


def test_optional_auth_scopes_and_generated_request_id(factory):
    token = "test-public-token-with-at-least-32-chars"
    with TestClient(create_app(Settings(public_api_token=token), factory)) as client:
        assert client.get("/health/live").status_code == 200
        assert client.get("/v1/jobs").status_code == 401
        assert client.get("/metrics").status_code == 401
        response = client.get(
            "/v1/jobs", headers={"Authorization": "Bearer " + token, "X-Request-ID": "untrusted"}
        )
        assert response.status_code == 200
        assert str(uuid4().__class__(response.headers["x-request-id"])) != "untrusted"
        assert (
            client.post(
                "/internal/dispatch", headers={"Authorization": "Bearer " + token}
            ).status_code
            == 401
        )


def test_scrape_outage_is_explicit_and_does_not_leak_database_error():
    def broken():
        raise OperationalError("select", {}, Exception("secret-password"))

    telemetry = Telemetry(broken)
    text = generate_latest(telemetry.registry).decode()
    assert "mlscheduler_database_up 0.0" in text and "secret-password" not in text


def test_exception_response_and_log_redaction(factory, caplog):
    app = create_app(session_factory=factory)

    @app.get("/test-failure")
    def fail():
        raise RuntimeError("private-payload-and-secret")

    with TestClient(app) as client:
        response = client.get("/test-failure")
    assert response.status_code == 500
    assert response.json() == {"detail": "Internal server error"}
    assert "private-payload" not in response.text
    assert "private-payload" not in caplog.text
    failed = next(r for r in caplog.records if r.getMessage() == "request_failed")
    assert failed.error_type == "RuntimeError"
    assert failed.request_id == response.headers["x-request-id"]


def test_chunked_body_limit_rejects_without_content_length(factory):
    app = create_app(Settings(max_request_bytes=1024), factory)

    async def run():
        sent = []
        delivered = False

        async def receive():
            nonlocal delivered
            assert not delivered
            delivered = True
            return {"type": "http.request", "body": b" " * 1025, "more_body": False}

        async def send(message):
            sent.append(message)

        await app(
            {
                "type": "http",
                "method": "POST",
                "path": "/v1/jobs",
                "raw_path": b"/v1/jobs",
                "query_string": b"",
                "headers": [(b"content-type", b"application/json")],
                "scheme": "http",
                "server": ("test", 80),
                "client": ("test", 1),
                "http_version": "1.1",
            },
            receive,
            send,
        )
        assert next(m["status"] for m in sent if m["type"] == "http.response.start") == 413

    asyncio.run(run())


def test_declared_body_limit_and_registry_isolation(factory):
    for _ in range(2):
        with TestClient(create_app(Settings(max_request_bytes=1024), factory)) as client:
            assert client.post("/v1/jobs", content=b"x" * 1025).status_code == 413
            assert client.get("/health/ready").status_code == 200
            assert client.get("/metrics").status_code == 200


def test_log_formatter_and_configuration_constraints():
    record = logging.LogRecord("test", logging.INFO, "file", 1, "job_finished", (), None)
    record.job_id = "job-123"
    body = json.loads(JsonFormatter("worker").format(record))
    assert body["event"] == "job_finished" and body["job_id"] == "job-123"
    for url in ("ftp://host", "http://user:secret@host", "http://host?token=secret"):
        with pytest.raises(ValidationError):
            Settings(api_url=url)


@pytest.mark.postgres
def test_postgres_timeouts_keep_schema_and_report_outage(postgres_engine):
    settings = Settings(database_lock_timeout_ms=100, database_statement_timeout_ms=1000)
    engine = make_engine(postgres_engine.url.render_as_string(hide_password=False), settings)
    try:
        with postgres_engine.connect() as blocker, engine.connect() as probe:
            assert probe.exec_driver_sql("SELECT current_schema()").scalar() == (
                blocker.exec_driver_sql("SELECT current_schema()").scalar()
            )
            assert probe.exec_driver_sql("SHOW lock_timeout").scalar() == "100ms"
            blocker.exec_driver_sql("LOCK TABLE jobs IN ACCESS EXCLUSIVE MODE")
            try:
                with TestClient(create_app(session_factory=make_session_factory(engine))) as client:
                    assert client.get("/health/live").status_code == 200
                    response = client.get("/v1/jobs")
                    assert response.status_code == 503 and response.headers["retry-after"] == "1"
                    assert response.json() == {"detail": "Database unavailable"}
                    assert "mlscheduler_database_up 0.0" in client.get("/metrics").text
                    assert client.get("/health/ready").status_code == 503
            finally:
                blocker.rollback()
        with TestClient(create_app(session_factory=make_session_factory(engine))) as client:
            assert client.get("/health/ready").status_code == 200
    finally:
        engine.dispose()
