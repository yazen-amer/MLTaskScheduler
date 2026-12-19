from collections.abc import Iterator
from contextlib import asynccontextmanager
from hmac import compare_digest
from time import perf_counter
from uuid import UUID

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Response
from fastapi.responses import JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from mlscheduler import cluster
from mlscheduler.config import Settings
from mlscheduler.db import make_engine, make_session_factory
from mlscheduler.errors import MissingWorker
from mlscheduler.models import Attempt, JobStatus, Worker
from mlscheduler.observability import RequestTelemetry, Telemetry, configure_logging
from mlscheduler.policies import Strategy
from mlscheduler.schemas import (
    Assignment,
    AttemptView,
    Completion,
    Heartbeat,
    JobSubmission,
    JobView,
    ResourceReport,
    WorkerRegistration,
    WorkerView,
)
from mlscheduler.service import (
    MissingJob,
    TransitionConflict,
    cancel_job,
    get_job,
    list_jobs,
    submit_job,
)


def create_app(settings: Settings | None = None, session_factory=None) -> FastAPI:
    settings = settings or Settings()
    factory = session_factory
    engine = None
    if factory is None:
        configure_logging("api")
        engine = make_engine(settings.database_url, settings)
        factory = make_session_factory(engine)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        yield
        if engine is not None:
            engine.dispose()

    app = FastAPI(title="ML Workload Scheduler", version="0.1.0", lifespan=lifespan)
    telemetry = Telemetry(factory)
    app.state.telemetry = telemetry
    app.add_middleware(
        RequestTelemetry, telemetry=telemetry, max_request_bytes=settings.max_request_bytes
    )

    def session_dependency() -> Iterator[Session]:
        with factory() as session:
            yield session

    def require_cluster_token(x_cluster_token: str = Header(default="")):
        if not compare_digest(x_cluster_token.encode(), settings.cluster_token.encode()):
            raise HTTPException(401, "Invalid cluster token")

    def require_public_token(authorization: str = Header(default="")):
        if settings.public_api_token is not None and not compare_digest(
            authorization.encode(), ("Bearer " + settings.public_api_token).encode()
        ):
            raise HTTPException(
                401, "Bearer token required", headers={"WWW-Authenticate": "Bearer"}
            )

    public = [Depends(require_public_token)]

    @app.exception_handler(SQLAlchemyError)
    async def database_error_handler(request, exc):
        return JSONResponse(
            status_code=503,
            content={"detail": "Database unavailable"},
            headers={"Retry-After": "1"},
        )

    @app.exception_handler(MissingWorker)
    async def missing_worker_handler(request, exc):
        return JSONResponse(status_code=404, content={"detail": "Worker not found"})

    @app.exception_handler(MissingJob)
    async def missing_handler(request, exc):
        return JSONResponse(status_code=404, content={"detail": "Job not found"})

    @app.exception_handler(TransitionConflict)
    async def conflict_handler(request, exc):
        return JSONResponse(
            status_code=409, content={"detail": "State, ownership, or payload conflict"}
        )

    @app.get("/health/live")
    def live():
        return {"status": "ok"}

    @app.get("/health/ready")
    def ready(session: Session = Depends(session_dependency)):
        try:
            # Check schema presence as well as connectivity.
            session.execute(text("SELECT id FROM jobs LIMIT 0"))
            if session.scalar(text("SELECT version_num FROM alembic_version")) != "0004":
                raise HTTPException(503, "Database migration not ready")
        except SQLAlchemyError as exc:
            raise HTTPException(503, "Database not ready") from exc
        return {"status": "ready"}

    @app.get("/metrics", dependencies=public)
    def metrics():
        return Response(generate_latest(telemetry.registry), media_type=CONTENT_TYPE_LATEST)

    @app.post("/v1/jobs", response_model=JobView, status_code=201, dependencies=public)
    def submit(
        body: JobSubmission,
        response: Response,
        idempotency_key: str | None = Header(
            default=None, min_length=1, max_length=128, pattern=r"^[A-Za-z0-9._:-]+$"
        ),
        session: Session = Depends(session_dependency),
    ):
        job = submit_job(session, body, idempotency_key)
        response.headers["Location"] = f"/v1/jobs/{job.id}"
        return job

    @app.get("/v1/jobs", response_model=list[JobView], dependencies=public)
    def listing(
        status: JobStatus | None = None,
        limit: int = Query(50, ge=1, le=200),
        offset: int = Query(0, ge=0),
        session: Session = Depends(session_dependency),
    ):
        return list_jobs(session, status, limit, offset)

    @app.get("/v1/jobs/{job_id}", response_model=JobView, dependencies=public)
    def read(job_id: UUID, session: Session = Depends(session_dependency)):
        return get_job(session, job_id)

    @app.get("/v1/jobs/{job_id}/attempts", response_model=list[AttemptView], dependencies=public)
    def attempts(job_id: UUID, session: Session = Depends(session_dependency)):
        get_job(session, job_id)
        return list(
            session.scalars(
                select(Attempt).where(Attempt.job_id == job_id).order_by(Attempt.number)
            )
        )

    @app.post("/v1/jobs/{job_id}/cancel", response_model=JobView, dependencies=public)
    def cancel(job_id: UUID, session: Session = Depends(session_dependency)):
        return cancel_job(session, job_id)

    @app.get("/v1/workers", response_model=list[WorkerView], dependencies=public)
    def workers(session: Session = Depends(session_dependency)):
        return list(session.scalars(select(Worker).order_by(Worker.id)))

    internal = [Depends(require_cluster_token)]

    @app.post("/internal/workers", response_model=WorkerView, dependencies=internal)
    def register(body: WorkerRegistration, session: Session = Depends(session_dependency)):
        return cluster.register_worker(session, body, settings)

    @app.post("/internal/dispatch", dependencies=internal)
    def dispatch(strategy: Strategy | None = None, session: Session = Depends(session_dependency)):
        start = perf_counter()
        assigned = cluster.dispatch(session, strategy or settings.scheduling_strategy, settings)
        elapsed = perf_counter() - start
        policy = (strategy or settings.scheduling_strategy).value
        telemetry.dispatch.labels(policy).observe(elapsed)
        telemetry.assigned.labels(policy).inc(assigned)
        return {"assigned": assigned, "elapsed_ms": elapsed * 1000}

    @app.post("/internal/recover", dependencies=internal)
    def recover(session: Session = Depends(session_dependency)):
        from mlscheduler.recovery import recover as recover_expired

        return {"recovered": recover_expired(session, settings)}

    @app.post("/internal/workers/{worker_id}/heartbeat", dependencies=internal)
    def heartbeat(worker_id: UUID, body: Heartbeat, session: Session = Depends(session_dependency)):
        return cluster.heartbeat(session, worker_id, body, settings)

    @app.get("/v1/scheduling", dependencies=public)
    def scheduling():
        return {
            "strategy": settings.scheduling_strategy,
            "queue_order": "priority_desc_then_fifo",
            "backfill": True,
            "batch_size": 64,
        }

    @app.post(
        "/internal/workers/{worker_id}/claim",
        response_model=list[Assignment],
        dependencies=internal,
    )
    def claim(worker_id: UUID, session: Session = Depends(session_dependency)):
        return cluster.claim_assignments(session, worker_id, settings)

    @app.post(
        "/internal/workers/{worker_id}/jobs/{job_id}/complete",
        response_model=JobView,
        dependencies=internal,
    )
    def complete(
        worker_id: UUID,
        job_id: UUID,
        body: Completion,
        session: Session = Depends(session_dependency),
    ):
        return cluster.complete_job(session, worker_id, job_id, body, settings)

    @app.post(
        "/internal/workers/{worker_id}/resources", response_model=WorkerView, dependencies=internal
    )
    def report(
        worker_id: UUID, body: ResourceReport, session: Session = Depends(session_dependency)
    ):
        return cluster.report_resources(session, worker_id, body.rss_mb)

    @app.post(
        "/internal/workers/{worker_id}/drain", response_model=WorkerView, dependencies=internal
    )
    def drain(worker_id: UUID, session: Session = Depends(session_dependency)):
        return cluster.drain_worker(session, worker_id)

    return app
