"""Per-process HTTP telemetry and database-backed snapshots with bounded labels."""

import json
import logging
from datetime import UTC, datetime
from time import perf_counter
from uuid import uuid4

from prometheus_client import CollectorRegistry, Counter, Histogram
from prometheus_client.core import GaugeMetricFamily
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException

from mlscheduler.clock import database_now
from mlscheduler.models import Attempt, Job, JobStatus, Worker


class JsonFormatter(logging.Formatter):
    def __init__(self, service):
        super().__init__()
        self.service = service

    def format(self, record):
        body = {
            "timestamp": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "service": self.service,
            "event": record.getMessage(),
        }
        for key in (
            "request_id",
            "method",
            "route",
            "status",
            "duration_seconds",
            "worker_id",
            "job_id",
            "assigned",
            "error_type",
            "outcome",
        ):
            if hasattr(record, key):
                body[key] = getattr(record, key)
        return json.dumps(body, ensure_ascii=True)


def configure_logging(service):
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter(service))
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)


class DatabaseCollector:
    def __init__(self, factory):
        self.factory = factory

    def describe(self):
        return []  # Never query the database during registry registration.

    def collect(self):
        try:
            with self.factory() as session:
                now = database_now(session)
                jobs = dict(
                    session.execute(select(Job.status, func.count()).group_by(Job.status)).all()
                )
                attempts = dict(
                    session.execute(
                        select(Attempt.status, func.count()).group_by(Attempt.status)
                    ).all()
                )
                live = (Worker.retired.is_(False), Worker.expires_at > now)
                workers = session.scalar(select(func.count()).select_from(Worker).where(*live))
                reserved = session.execute(
                    select(
                        func.coalesce(func.sum(Worker.reserved_cpu), 0),
                        func.coalesce(func.sum(Worker.reserved_memory_mb), 0),
                        func.coalesce(func.sum(Worker.reported_rss_mb), 0),
                    ).where(*live)
                ).one()
        except SQLAlchemyError:
            yield GaugeMetricFamily("mlscheduler_database_up", "Database scrape succeeded", value=0)
            return
        yield GaugeMetricFamily("mlscheduler_database_up", "Database scrape succeeded", value=1)
        gauge = GaugeMetricFamily(
            "mlscheduler_jobs", "Durable jobs by current state", labels=["state"]
        )
        for status in JobStatus:
            gauge.add_metric([status.value], jobs.get(status, 0))
        yield gauge
        gauge = GaugeMetricFamily(
            "mlscheduler_attempts", "Durable attempts by state", labels=["state"]
        )
        for state in ("assigned", "running", "succeeded", "failed", "expired", "cancelled"):
            gauge.add_metric([state], attempts.get(state, 0))
        yield gauge
        yield GaugeMetricFamily(
            "mlscheduler_live_workers", "Unexpired non-retired workers", value=workers
        )
        for name, help_text, value in (
            (
                "reserved_cpu_slots",
                "Reserved slots on live workers; not physical CPU use",
                reserved[0],
            ),
            (
                "reserved_memory_bytes",
                "Admission reservations on live workers",
                reserved[1] * 1048576,
            ),
            (
                "reported_rss_bytes",
                "Last process-tree RSS reports on live workers",
                reserved[2] * 1048576,
            ),
        ):
            yield GaugeMetricFamily("mlscheduler_" + name, help_text, value=value)


class Telemetry:
    def __init__(self, factory):
        self.registry = CollectorRegistry()
        self.registry.register(DatabaseCollector(factory))
        self.requests = Counter(
            "mlscheduler_http_requests_total",
            "Completed HTTP requests",
            ["method", "route", "status"],
            registry=self.registry,
        )
        self.latency = Histogram(
            "mlscheduler_http_duration_seconds",
            "ASGI request elapsed time",
            ["method", "route"],
            registry=self.registry,
            buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10),
        )
        self.dispatch = Histogram(
            "mlscheduler_dispatch_duration_seconds",
            "Recovery plus placement",
            ["strategy"],
            registry=self.registry,
        )
        self.assigned = Counter(
            "mlscheduler_assignments_total",
            "Committed assignments in this process",
            ["strategy"],
            registry=self.registry,
        )


class BodyTooLarge(HTTPException):
    def __init__(self):
        super().__init__(413, "Request body too large", headers={"Connection": "close"})


class RequestTelemetry:
    def __init__(self, app, telemetry, max_request_bytes):
        self.app, self.telemetry, self.limit = app, telemetry, max_request_bytes
        self.logger = logging.getLogger("mlscheduler.http")
        self.logger.setLevel(logging.INFO)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        request_id, started = str(uuid4()), perf_counter()
        status, response_started, received = 500, False, 0

        async def limited_receive():
            nonlocal received
            message = await receive()
            received += len(message.get("body", b""))
            if received > self.limit:
                raise BodyTooLarge
            return message

        async def traced_send(message):
            nonlocal status, response_started
            if message["type"] == "http.response.start":
                status, response_started = message["status"], True
                message = {
                    **message,
                    "headers": [
                        *message.get("headers", []),
                        (b"x-request-id", request_id.encode()),
                    ],
                }
            await send(message)

        async def reject(code, detail):
            await traced_send(
                {
                    "type": "http.response.start",
                    "status": code,
                    "headers": [(b"content-type", b"application/json"), (b"connection", b"close")],
                }
            )
            await traced_send(
                {"type": "http.response.body", "body": json.dumps({"detail": detail}).encode()}
            )

        try:
            lengths = [v for k, v in scope.get("headers", []) if k == b"content-length"]
            if lengths and (len(lengths) != 1 or not lengths[0].isdigit()):
                await reject(400, "Invalid Content-Length")
            elif lengths and int(lengths[0]) > self.limit:
                await reject(413, "Request body too large")
            else:
                await self.app(scope, limited_receive, traced_send)
        except BodyTooLarge:
            if response_started:
                raise
            await reject(413, "Request body too large")
        except Exception as error:
            # Never put SQL parameters, request bodies or credentials in error logs/responses.
            self.logger.error(
                "request_failed",
                extra={"request_id": request_id, "error_type": type(error).__name__},
            )
            if response_started:
                raise
            await reject(500, "Internal server error")
        finally:
            elapsed = perf_counter() - started
            route = getattr(scope.get("route"), "path", "unmatched")
            method = (
                scope["method"]
                if scope["method"] in {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"}
                else "OTHER"
            )
            self.telemetry.requests.labels(method, route, str(status)).inc()
            self.telemetry.latency.labels(method, route).observe(elapsed)
            self.logger.info(
                "http_request",
                extra={
                    "request_id": request_id,
                    "method": method,
                    "route": route,
                    "status": status,
                    "duration_seconds": elapsed,
                },
            )
