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
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from mlscheduler.db import Base


class JobStatus(enum.StrEnum):
    QUEUED = "queued"
    ASSIGNED = "assigned"
    RUNNING = "running"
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


class SchedulerState(Base):
    __tablename__ = "scheduler_state"
    __table_args__ = (CheckConstraint("id = 1", name="scheduler_singleton"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    last_worker_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
