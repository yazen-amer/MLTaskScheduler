from collections.abc import Iterator
from contextlib import asynccontextmanager
from uuid import UUID

from fastapi import Depends, FastAPI, HTTPException, Query, Response
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from mlscheduler.config import Settings
from mlscheduler.db import make_engine, make_session_factory
from mlscheduler.models import JobStatus
from mlscheduler.schemas import JobSubmission, JobView
from mlscheduler.service import (
    MissingJob,
    TransitionConflict,
    cancel_job,
    get_job,
    list_jobs,
    submit_job,
)


def create_app(settings: Settings | None = None, session_factory=None) -> FastAPI:
    factory = session_factory
    engine = None
    if factory is None:
        engine = make_engine((settings or Settings()).database_url)
        factory = make_session_factory(engine)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        yield
        if engine is not None:
            engine.dispose()

    app = FastAPI(title="ML Workload Scheduler", version="0.1.0", lifespan=lifespan)

    def session_dependency() -> Iterator[Session]:
        with factory() as session:
            yield session

    @app.exception_handler(MissingJob)
    async def missing_handler(request, exc):
        return JSONResponse(status_code=404, content={"detail": "Job not found"})

    @app.exception_handler(TransitionConflict)
    async def conflict_handler(request, exc):
        return JSONResponse(
            status_code=409, content={"detail": "Job cannot be cancelled in this state"}
        )

    @app.get("/health/live")
    def live():
        return {"status": "ok"}

    @app.get("/health/ready")
    def ready(session: Session = Depends(session_dependency)):
        try:
            # Check schema presence as well as connectivity.
            session.execute(text("SELECT id FROM jobs LIMIT 0"))
        except SQLAlchemyError as exc:
            raise HTTPException(503, "Database not ready") from exc
        return {"status": "ready"}

    @app.post("/v1/jobs", response_model=JobView, status_code=201)
    def submit(
        body: JobSubmission, response: Response, session: Session = Depends(session_dependency)
    ):
        job = submit_job(session, body)
        response.headers["Location"] = f"/v1/jobs/{job.id}"
        return job

    @app.get("/v1/jobs", response_model=list[JobView])
    def listing(
        status: JobStatus | None = None,
        limit: int = Query(50, ge=1, le=200),
        offset: int = Query(0, ge=0),
        session: Session = Depends(session_dependency),
    ):
        return list_jobs(session, status, limit, offset)

    @app.get("/v1/jobs/{job_id}", response_model=JobView)
    def read(job_id: UUID, session: Session = Depends(session_dependency)):
        return get_job(session, job_id)

    @app.post("/v1/jobs/{job_id}/cancel", response_model=JobView)
    def cancel(job_id: UUID, session: Session = Depends(session_dependency)):
        return cancel_job(session, job_id)

    return app
