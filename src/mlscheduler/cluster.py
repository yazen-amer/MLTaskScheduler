"""Transactional execution protocol. Production concurrency semantics require PostgreSQL."""

from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import and_, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from mlscheduler.models import Job, JobStatus, SchedulerState, Worker
from mlscheduler.policies import Capacity, Request, Strategy, choose_worker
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


def dispatch(session: Session, strategy: Strategy = Strategy.FIFO) -> int:
    # Every multi-row protocol operation locks workers before jobs, in UUID order.
    # Locking capacity as well as jobs prevents concurrent dispatchers overbooking a worker.
    state = None
    if strategy == Strategy.ROUND_ROBIN:
        # The cursor survives API restarts; lock it before workers, never after them.
        state = session.scalar(
            select(SchedulerState).where(SchedulerState.id == 1).with_for_update()
        )
        if state is None:
            raise RuntimeError("Scheduler state missing; apply migration 0003")
    workers = list(
        session.scalars(
            select(Worker).where(Worker.accepting.is_(True)).order_by(Worker.id).with_for_update()
        )
    )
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
        .where(Job.status == JobStatus.QUEUED, Job.gpu == 0, or_(*fits))
        .order_by(Job.priority.desc(), Job.created_at, Job.id)
        .limit(64)
        .with_for_update(skip_locked=True)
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
        job.assigned_at = job.updated_at = datetime.now(UTC)
        if state:
            state.last_worker_id = worker.id
        placed += 1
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
