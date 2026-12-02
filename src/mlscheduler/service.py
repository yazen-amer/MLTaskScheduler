from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from mlscheduler.models import Job, JobStatus, WorkloadKind
from mlscheduler.schemas import InferenceJob, TrainingJob


class MissingJob(Exception):
    pass


class TransitionConflict(Exception):
    pass


def submit_job(session: Session, submission: InferenceJob | TrainingJob) -> Job:
    job = Job(
        kind=WorkloadKind(submission.kind),
        parameters=submission.parameters.model_dump(),
        priority=submission.priority,
        **submission.resources.model_dump(),
    )
    session.add(job)
    session.commit()
    session.refresh(job)
    return job


def get_job(session: Session, job_id: UUID) -> Job:
    job = session.get(Job, job_id)
    if job is None:
        raise MissingJob
    return job


def list_jobs(session: Session, status: JobStatus | None, limit: int, offset: int) -> list[Job]:
    query = select(Job)
    if status is not None:
        query = query.where(Job.status == status)
    return list(session.scalars(query.order_by(Job.created_at, Job.id).limit(limit).offset(offset)))


def cancel_job(session: Session, job_id: UUID) -> Job:
    # One SQL statement makes the queued -> cancelled check and write atomic.
    changed = session.execute(
        update(Job)
        .where(Job.id == job_id, Job.status == JobStatus.QUEUED)
        .values(status=JobStatus.CANCELLED, updated_at=datetime.now(UTC), version=Job.version + 1)
        .execution_options(synchronize_session=False)
    ).rowcount
    session.commit()
    session.expire_all()
    job = get_job(session, job_id)
    if not changed and job.status != JobStatus.CANCELLED:
        raise TransitionConflict
    return job
