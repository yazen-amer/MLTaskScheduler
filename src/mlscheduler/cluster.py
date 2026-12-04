"""Transactional execution protocol. Production concurrency semantics require PostgreSQL."""

from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from mlscheduler.models import Job, JobStatus, Worker
from mlscheduler.schemas import Completion, WorkerRegistration
from mlscheduler.service import MissingJob, TransitionConflict


class MissingWorker(Exception):
    pass


def get_worker(session: Session, worker_id: UUID) -> Worker:
    worker = session.scalar(select(Worker).where(Worker.id == worker_id).with_for_update())
    if worker is None:
        raise MissingWorker
    return worker


def register_worker(session: Session, body: WorkerRegistration) -> Worker:
    worker = session.get(Worker, body.id)
    if worker is None:
        worker = Worker(**body.model_dump())
        session.add(worker)
        try:
            session.commit()
            session.refresh(worker)
            return worker
        except IntegrityError:
            # A response retry can race with the original registration.
            session.rollback()
            worker = session.get(Worker, body.id)
            if worker is None:
                raise
    if any(getattr(worker, key) != value for key, value in body.model_dump().items()):
        raise TransitionConflict
    return worker


def dispatch(session: Session) -> int:
    # Every multi-row protocol operation locks workers before jobs, in UUID order.
    # Locking capacity as well as jobs prevents concurrent dispatchers overbooking a worker.
    workers = list(session.scalars(select(Worker).order_by(Worker.id).with_for_update()))
    jobs = session.scalars(
        select(Job)
        .where(Job.status == JobStatus.QUEUED)
        .order_by(Job.created_at, Job.id)
        .limit(64)
        .with_for_update(skip_locked=True)
    )
    placed = 0
    for job in jobs:
        for worker in workers:
            if (
                worker.accepting
                and job.gpu == 0
                and worker.reserved_cpu + job.cpu <= worker.cpu
                and worker.reserved_memory_mb + job.memory_mb <= worker.memory_mb
                and worker.reserved_jobs < worker.max_jobs
            ):
                worker.reserved_cpu += job.cpu
                worker.reserved_memory_mb += job.memory_mb
                worker.reserved_jobs += 1
                job.worker_id = worker.id
                job.assignment_token = uuid4()
                job.status = JobStatus.ASSIGNED
                job.assigned_at = job.updated_at = datetime.now(UTC)
                placed += 1
                break
    session.commit()
    return placed


def claim_assignments(session: Session, worker_id: UUID) -> list[Job]:
    worker = get_worker(session, worker_id)
    jobs = list(
        session.scalars(
            select(Job)
            .where(
                Job.worker_id == worker.id, Job.status.in_([JobStatus.ASSIGNED, JobStatus.RUNNING])
            )
            .order_by(Job.created_at, Job.id)
            .with_for_update()
        )
    )
    for job in jobs:
        if job.status == JobStatus.ASSIGNED:
            job.status = JobStatus.RUNNING
            job.started_at = job.updated_at = datetime.now(UTC)
    session.commit()
    # Running assignments are returned again if an earlier HTTP response was lost.
    # The worker keeps an in-memory map and never submits the same token twice.
    for job in jobs:
        session.refresh(job)
    return jobs


def complete_job(session: Session, worker_id: UUID, job_id: UUID, body: Completion) -> Job:
    worker = get_worker(session, worker_id)
    job = session.scalar(select(Job).where(Job.id == job_id).with_for_update())
    if job is None:
        raise MissingJob
    if job.worker_id != worker.id or job.assignment_token != body.assignment_token:
        raise TransitionConflict
    result = body.result.model_dump() if body.result else None
    if job.status in (JobStatus.SUCCEEDED, JobStatus.FAILED):
        if (job.status.value, job.result, job.error) != (body.outcome, result, body.error):
            raise TransitionConflict
        return job  # Identical response retry: no second reservation release.
    if job.status != JobStatus.RUNNING:
        raise TransitionConflict
    if body.result is not None and body.result.workload != job.kind.value:
        raise TransitionConflict
    job.status = JobStatus(body.outcome)
    job.result, job.error = result, body.error
    job.finished_at = job.updated_at = datetime.now(UTC)
    worker.reserved_cpu -= job.cpu
    worker.reserved_memory_mb -= job.memory_mb
    worker.reserved_jobs -= 1
    session.commit()
    session.refresh(job)
    return job


def report_resources(session: Session, worker_id: UUID, rss_mb: int) -> Worker:
    worker = get_worker(session, worker_id)
    worker.reported_rss_mb = rss_mb
    worker.last_report_at = datetime.now(UTC)
    session.commit()
    session.refresh(worker)
    return worker


def drain_worker(session: Session, worker_id: UUID) -> Worker:
    worker = get_worker(session, worker_id)
    worker.accepting = False
    session.commit()
    session.refresh(worker)
    return worker
