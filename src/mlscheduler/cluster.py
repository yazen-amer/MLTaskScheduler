"""Transactional execution protocol. Production concurrency semantics require PostgreSQL."""

import hashlib
import json
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import and_, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from mlscheduler.clock import database_now, utc
from mlscheduler.config import Settings
from mlscheduler.errors import MissingJob, TransitionConflict
from mlscheduler.models import Attempt, Job, JobStatus, SchedulerState, Worker
from mlscheduler.policies import Capacity, Request, Strategy, choose_worker
from mlscheduler.recovery import ACTIVE, finish_attempt, lock_worker, recover, require_live
from mlscheduler.schemas import Completion, Heartbeat, WorkerRegistration


def get_worker(session: Session, worker_id: UUID) -> Worker:
    return lock_worker(session, worker_id)


def register_worker(
    session: Session, body: WorkerRegistration, settings: Settings | None = None
) -> Worker:
    settings = settings or Settings()
    worker = session.get(Worker, body.id)
    if worker is None:
        now = database_now(session)
        worker = Worker(
            **body.model_dump(),
            registered_at=now,
            expires_at=now + timedelta(seconds=settings.worker_timeout_seconds),
        )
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


def dispatch(
    session: Session, strategy: Strategy = Strategy.FIFO, settings: Settings | None = None
) -> int:
    settings = settings or Settings()
    recover(session, settings)
    # Every multi-row protocol operation locks workers before jobs, in UUID order.
    # Locking capacity as well as jobs prevents concurrent dispatchers overbooking a worker.
    state = None
    if strategy == Strategy.ROUND_ROBIN:
        # The cursor survives API restarts; lock it before workers, never after them.
        state = session.scalar(
            select(SchedulerState)
            .where(SchedulerState.id == 1)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if state is None:
            raise RuntimeError("Scheduler state missing; apply migration 0003")
    workers = list(
        session.scalars(
            select(Worker)
            .where(Worker.accepting.is_(True), Worker.retired.is_(False))
            .order_by(Worker.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )
    now = database_now(session)
    workers = [w for w in workers if w.expires_at is not None and utc(w.expires_at) > now]
    fits = [
        and_(Job.cpu <= w.cpu - w.reserved_cpu, Job.memory_mb <= w.memory_mb - w.reserved_memory_mb)
        for w in workers
        if w.reserved_jobs < w.max_jobs
    ]
    if not fits:
        session.commit()
        return 0
    jobs = session.scalars(
        select(Job)
        # Feasibility BEFORE LIMIT prevents infeasible rows from hiding runnable jobs.
        .where(
            Job.status == JobStatus.QUEUED,
            Job.gpu == 0,
            or_(*fits),
            or_(Job.next_eligible_at.is_(None), Job.next_eligible_at <= now),
        )
        .order_by(Job.priority.desc(), Job.created_at, Job.id)
        .limit(64)
        .with_for_update(skip_locked=True)
        .execution_options(populate_existing=True)
    )
    placed = 0
    by_id = {worker.id: worker for worker in workers}
    for job in jobs:
        selected = choose_worker(
            Request(job.cpu, job.memory_mb, job.gpu),
            [Capacity.from_worker(w) for w in workers],
            strategy,
            state.last_worker_id if state else None,
        )
        if selected is None:
            continue  # Earlier placements may have consumed the query's initial free capacity.
        worker = by_id[selected.id]
        worker.reserved_cpu += job.cpu
        worker.reserved_memory_mb += job.memory_mb
        worker.reserved_jobs += 1
        job.worker_id = worker.id
        job.assignment_token = uuid4()
        job.status = JobStatus.ASSIGNED
        job.assigned_at = job.updated_at = now
        job.error, job.result, job.next_eligible_at = None, None, None
        job.attempt_count += 1
        session.add(
            Attempt(
                token=job.assignment_token,
                job_id=job.id,
                worker_id=worker.id,
                number=job.attempt_count,
                status="assigned",
                assigned_at=now,
                lease_expires_at=now + timedelta(seconds=settings.job_lease_seconds),
            )
        )
        if state:
            state.last_worker_id = worker.id
        placed += 1
    session.commit()
    return placed


def claim_assignments(
    session: Session, worker_id: UUID, settings: Settings | None = None
) -> list[Job]:
    settings = settings or Settings()
    worker = get_worker(session, worker_id)
    jobs = list(
        session.scalars(
            select(Job)
            .where(Job.worker_id == worker.id, Job.status.in_(ACTIVE))
            .order_by(Job.created_at, Job.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )
    now = database_now(session)
    require_live(worker, now)
    valid = []
    for job in jobs:
        attempt = session.get(Attempt, job.assignment_token, populate_existing=True)
        if attempt is None or utc(attempt.lease_expires_at) <= now:
            continue
        valid.append(job)
        if job.status == JobStatus.ASSIGNED:
            job.status = JobStatus.RUNNING
            job.started_at = job.updated_at = now
            attempt.status, attempt.started_at = "running", now
            attempt.lease_expires_at = now + timedelta(seconds=settings.job_lease_seconds)
    session.commit()
    # Running assignments are returned again if an earlier HTTP response was lost.
    # The worker keeps an in-memory map and never submits the same token twice.
    for job in valid:
        session.refresh(job)
    return valid


def complete_job(
    session: Session,
    worker_id: UUID,
    job_id: UUID,
    body: Completion,
    settings: Settings | None = None,
) -> Job:
    settings = settings or Settings()
    worker = get_worker(session, worker_id)
    job = session.scalar(
        select(Job)
        .where(Job.id == job_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if job is None:
        raise MissingJob
    attempt = session.get(Attempt, body.assignment_token, populate_existing=True)
    if attempt is None or attempt.worker_id != worker.id or attempt.job_id != job.id:
        raise TransitionConflict
    report_hash = hashlib.sha256(
        json.dumps(body.model_dump(mode="json"), sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    if attempt.report_hash is not None:
        if attempt.report_hash != report_hash:
            raise TransitionConflict
        return job  # A durable receipt survives retries even after a newer attempt starts.
    now = database_now(session)
    require_live(worker, now)
    if (
        job.worker_id != worker.id
        or job.assignment_token != attempt.token
        or utc(attempt.lease_expires_at) <= now
    ):
        raise TransitionConflict
    if body.outcome == "cancelled":
        if job.status != JobStatus.CANCELLING:
            raise TransitionConflict
    elif job.status != JobStatus.RUNNING:
        raise TransitionConflict
    if body.result is not None and body.result.workload != job.kind.value:
        raise TransitionConflict
    finish_attempt(worker, job, attempt, body.outcome, body.error, now, body.retryable, settings)
    attempt.report_hash = report_hash
    if body.outcome == "succeeded":
        job.result = body.result.model_dump()
    session.commit()
    session.refresh(job)
    return job


def heartbeat(
    session: Session, worker_id: UUID, body: Heartbeat, settings: Settings | None = None
) -> dict:
    settings = settings or Settings()
    worker = get_worker(session, worker_id)
    jobs = list(
        session.scalars(
            select(Job)
            .where(Job.worker_id == worker_id, Job.status.in_(ACTIVE))
            .order_by(Job.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )
    now = database_now(session)
    require_live(worker, now)
    if body.sequence <= worker.heartbeat_sequence:
        raise TransitionConflict
    worker.heartbeat_sequence = body.sequence
    worker.last_heartbeat_at = worker.last_report_at = now
    worker.expires_at = now + timedelta(seconds=settings.worker_timeout_seconds)
    worker.reported_rss_mb = body.rss_mb
    owned, cancelling = [], []
    for job in jobs:
        attempt = session.get(Attempt, job.assignment_token, populate_existing=True)
        if attempt is None or utc(attempt.lease_expires_at) <= now:
            continue  # An expired lease cannot be revived, even by a live worker.
        if attempt.token in body.active_tokens:
            attempt.lease_expires_at = now + timedelta(seconds=settings.job_lease_seconds)
        owned.append(str(attempt.token))
        if job.status == JobStatus.CANCELLING:
            cancelling.append(str(attempt.token))
    session.commit()
    return {
        "sequence": body.sequence,
        "owned_tokens": owned,
        "cancel_tokens": cancelling,
        "safe_control_seconds": min(settings.worker_timeout_seconds, settings.job_lease_seconds)
        / 2,
    }


def report_resources(session: Session, worker_id: UUID, rss_mb: int) -> Worker:
    worker = get_worker(session, worker_id)
    require_live(worker, database_now(session))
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
