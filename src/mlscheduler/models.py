import enum
import uuid
from datetime import UTC, datetime

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from mlscheduler.db import Base


class JobStatus(enum.StrEnum):
    QUEUED = "queued"
    ASSIGNED = "assigned"
    RUNNING = "running"
    CANCELLING = "cancelling"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class WorkloadKind(enum.StrEnum):
    INFERENCE = "inference"
    TRAINING = "training"


def enum_type(cls):
    return Enum(
        cls,
        values_callable=lambda values: [v.value for v in values],
        native_enum=False,
        create_constraint=True,
    )


class Job(Base):
    __tablename__ = "jobs"
    __table_args__ = (
        CheckConstraint("cpu >= 1 AND memory_mb >= 64 AND gpu >= 0", name="valid_resources"),
        CheckConstraint("priority >= 0 AND priority <= 100", name="valid_priority"),
        CheckConstraint("version >= 1", name="valid_version"),
        CheckConstraint(
            "max_attempts >= 1 AND max_attempts <= 5 AND attempt_count >= 0 "
            "AND attempt_count <= max_attempts",
            name="job_attempt_budget",
        ),
        Index("ix_jobs_queue", "status", "created_at", "id"),
        Index("ix_jobs_worker_status", "worker_id", "status"),
        Index("ix_jobs_priority_queue", "status", "priority", "created_at", "id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    kind: Mapped[WorkloadKind] = mapped_column(enum_type(WorkloadKind))
    status: Mapped[JobStatus] = mapped_column(enum_type(JobStatus), default=JobStatus.QUEUED)
    parameters: Mapped[dict] = mapped_column(JSON)
    cpu: Mapped[int] = mapped_column(Integer)
    memory_mb: Mapped[int] = mapped_column(Integer)
    gpu: Mapped[int] = mapped_column(Integer, default=0)
    priority: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    version: Mapped[int] = mapped_column(Integer, default=1)
    error: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    worker_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("workers.id"), nullable=True)
    assignment_token: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    assigned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    result: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3)
    attempt_count: Mapped[int] = mapped_column(Integer, default=0)
    next_eligible_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    idempotency_key: Mapped[str | None] = mapped_column(String(128), unique=True, nullable=True)
    request_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)

    __mapper_args__ = {"version_id_col": version}


class Worker(Base):
    __tablename__ = "workers"
    __table_args__ = (
        CheckConstraint("cpu >= 1 AND memory_mb >= 64 AND max_jobs >= 1", name="worker_capacity"),
        CheckConstraint("reserved_cpu >= 0 AND reserved_cpu <= cpu", name="worker_cpu_reservation"),
        CheckConstraint(
            "reserved_memory_mb >= 0 AND reserved_memory_mb <= memory_mb",
            name="worker_memory_reservation",
        ),
        CheckConstraint(
            "reserved_jobs >= 0 AND reserved_jobs <= max_jobs", name="worker_job_slots"
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    cpu: Mapped[int] = mapped_column(Integer)
    memory_mb: Mapped[int] = mapped_column(Integer)
    max_jobs: Mapped[int] = mapped_column(Integer)
    accepting: Mapped[bool] = mapped_column(Boolean, default=True)
    reserved_cpu: Mapped[int] = mapped_column(Integer, default=0)
    reserved_memory_mb: Mapped[int] = mapped_column(Integer, default=0)
    reserved_jobs: Mapped[int] = mapped_column(Integer, default=0)
    reported_rss_mb: Mapped[int] = mapped_column(Integer, default=0)
    registered_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    last_report_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_heartbeat_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    retired: Mapped[bool] = mapped_column(Boolean, default=False)
    heartbeat_sequence: Mapped[int] = mapped_column(Integer, default=0)


class Attempt(Base):
    __tablename__ = "attempts"
    __table_args__ = (
        UniqueConstraint("job_id", "number", name="attempt_number_unique"),
        CheckConstraint("number >= 1", name="positive_attempt_number"),
        CheckConstraint(
            "status IN ('assigned','running','succeeded','failed','expired','cancelled')",
            name="attempt_status",
        ),
        Index("ix_attempts_job", "job_id"),
    )
    token: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    job_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("jobs.id"))
    worker_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workers.id"))
    number: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16))
    assigned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    lease_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    report_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)


class SchedulerState(Base):
    __tablename__ = "scheduler_state"
    __table_args__ = (CheckConstraint("id = 1", name="scheduler_singleton"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    last_worker_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
