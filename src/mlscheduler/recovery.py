"""Lease ownership and state transitions. Worker locks always precede job locks."""

from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import Uuid, any_, cast, select
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Session

from mlscheduler.clock import database_now, utc
from mlscheduler.config import Settings
from mlscheduler.errors import MissingJob, MissingWorker, TransitionConflict
from mlscheduler.models import Attempt, Job, JobStatus, Worker

ACTIVE = (JobStatus.ASSIGNED, JobStatus.RUNNING, JobStatus.CANCELLING)


def snapshot_membership(session: Session, column, values):
    """Match the locked snapshot without one PostgreSQL bind per historical ID."""
    if session.get_bind().dialect.name == "postgresql":
        return column == any_(cast(list(values), ARRAY(Uuid())))
    return column.in_(values)


def lock_worker(session: Session, worker_id: UUID) -> Worker:
    worker = session.scalar(
        select(Worker)
        .where(Worker.id == worker_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if worker is None:
        raise MissingWorker
    return worker


def lock_job(session: Session, job_id: UUID) -> Job:
    job = session.scalar(
        select(Job)
        .where(Job.id == job_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if job is None:
        raise MissingJob
    return job


def require_live(worker: Worker, now: datetime):
    if worker.retired or worker.expires_at is None or utc(worker.expires_at) <= now:
        raise TransitionConflict


def finish_attempt(
    worker: Worker,
    job: Job,
    attempt: Attempt,
    outcome: str,
    error: str | None,
    now: datetime,
    retryable: bool,
    settings: Settings,
):
    if attempt.status not in ("assigned", "running") or job.assignment_token != attempt.token:
        raise TransitionConflict
    worker.reserved_cpu -= job.cpu
    worker.reserved_memory_mb -= job.memory_mb
    worker.reserved_jobs -= 1
    attempt.status, attempt.error, attempt.finished_at = outcome, error, now
    job.error, job.updated_at = error, now
    if retryable and job.attempt_count < job.max_attempts and job.status != JobStatus.CANCELLING:
        job.status = JobStatus.QUEUED
        delay = min(30, settings.retry_backoff_seconds * 2 ** (job.attempt_count - 1))
        job.next_eligible_at = now + timedelta(seconds=delay)
        job.worker_id = job.assignment_token = None
        job.assigned_at = job.started_at = job.finished_at = None
        job.result = None
    else:
        job.status = JobStatus.FAILED if outcome == "expired" else JobStatus(outcome)
        job.finished_at = now
        job.next_eligible_at = None


def recover(session: Session, settings: Settings | None = None) -> int:
    settings = settings or Settings()
    workers = list(
        session.scalars(
            select(Worker)
            .order_by(Worker.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )
    by_worker = {worker.id: [] for worker in workers}
    jobs = (
        list(
            session.scalars(
                select(Job)
                .where(
                    snapshot_membership(session, Job.worker_id, by_worker), Job.status.in_(ACTIVE)
                )
                .order_by(Job.id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        )
        if workers
        else []
    )
    for job in jobs:
        by_worker[job.worker_id].append(job)
    tokens = [job.assignment_token for job in jobs if job.assignment_token is not None]
    attempts_by_token = (
        {
            attempt.token: attempt
            for attempt in session.scalars(
                select(Attempt)
                .where(snapshot_membership(session, Attempt.token, tokens))
                .execution_options(populate_existing=True)
            )
        }
        if tokens
        else {}
    )
    # Keep the same ownership locks; batch reads remove the per-worker SQL round trips.
    now = database_now(session)
    count = 0
    for worker in workers:
        attempts = [
            (job, attempts_by_token.get(job.assignment_token)) for job in by_worker[worker.id]
        ]
        lost = (
            worker.retired
            or worker.expires_at is None
            or utc(worker.expires_at) <= now
            or any(
                attempt is not None and utc(attempt.lease_expires_at) <= now
                for _, attempt in attempts
            )
        )
        if not lost:
            continue
        # Never recycle this incarnation's capacity while old computation may still exist.
        worker.retired, worker.accepting = True, False
        for job, attempt in attempts:
            if attempt is None:
                raise RuntimeError(
                    "Active job has no attempt; migration/ownership invariant broken"
                )
            cancelled = job.status == JobStatus.CANCELLING
            finish_attempt(
                worker,
                job,
                attempt,
                "cancelled" if cancelled else "expired",
                "Cancellation finalized after ownership expiry"
                if cancelled
                else "Execution ownership expired",
                now,
                not cancelled,
                settings,
            )
            count += 1
    session.commit()
    return count


def request_cancel(session: Session, job_id: UUID) -> Job:
    # Discovery is unlocked; validate after locking or retry without reversing lock order.
    for _ in range(10):
        owner = session.scalar(select(Job.worker_id).where(Job.id == job_id))
        worker = lock_worker(session, owner) if owner is not None else None
        job = lock_job(session, job_id)
        if job.worker_id != owner:
            session.rollback()
            continue
        now = database_now(session)
        if job.status == JobStatus.QUEUED:
            job.status, job.finished_at, job.updated_at = JobStatus.CANCELLED, now, now
            job.next_eligible_at = None
        elif job.status == JobStatus.ASSIGNED and worker is not None:
            attempt = session.get(Attempt, job.assignment_token, populate_existing=True)
            if attempt is None:
                raise TransitionConflict
            finish_attempt(worker, job, attempt, "cancelled", None, now, False, Settings())
        elif job.status == JobStatus.RUNNING and worker is not None:
            job.status, job.updated_at = JobStatus.CANCELLING, now
        elif job.status not in (JobStatus.CANCELLING, JobStatus.CANCELLED):
            raise TransitionConflict
        session.commit()
        session.refresh(job)
        return job
    raise TransitionConflict
