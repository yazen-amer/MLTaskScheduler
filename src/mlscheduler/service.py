import hashlib
import json
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from mlscheduler.errors import MissingJob, TransitionConflict
from mlscheduler.models import Job, JobStatus, WorkloadKind
from mlscheduler.recovery import request_cancel
from mlscheduler.schemas import InferenceJob, TrainingJob


def submit_job(
    session: Session, submission: InferenceJob | TrainingJob, idempotency_key: str | None = None
) -> Job:
    request_hash = hashlib.sha256(
        json.dumps(
            submission.model_dump(mode="json"), sort_keys=True, separators=(",", ":")
        ).encode()
    ).hexdigest()

    def existing():
        job = session.scalar(select(Job).where(Job.idempotency_key == idempotency_key))
        if job is not None and job.request_hash != request_hash:
            raise TransitionConflict
        return job

    if idempotency_key is not None and (job := existing()) is not None:
        return job
    job = Job(
        kind=WorkloadKind(submission.kind),
        parameters=submission.parameters.model_dump(),
        priority=submission.priority,
        max_attempts=submission.max_attempts,
        idempotency_key=idempotency_key,
        request_hash=request_hash,
        **submission.resources.model_dump(),
    )
    session.add(job)
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        if idempotency_key is not None and (original := existing()) is not None:
            return original
        raise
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
    return request_cancel(session, job_id)
