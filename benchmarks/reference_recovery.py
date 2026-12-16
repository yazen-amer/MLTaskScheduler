"""Frozen Phase 4 recovery implementation, benchmark comparator only.
Source: cd5a87f. Never imported by production code.
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from mlscheduler.clock import database_now, utc
from mlscheduler.config import Settings
from mlscheduler.models import Attempt, Job, JobStatus, Worker
from mlscheduler.recovery import ACTIVE, finish_attempt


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
    now = database_now(session)
    count = 0
    for worker in workers:
        jobs = list(
            session.scalars(
                select(Job)
                .where(Job.worker_id == worker.id, Job.status.in_(ACTIVE))
                .order_by(Job.id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        )
        attempts = [
            (job, session.get(Attempt, job.assignment_token, populate_existing=True))
            for job in jobs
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
