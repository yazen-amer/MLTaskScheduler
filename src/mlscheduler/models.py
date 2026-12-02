import enum
import uuid
from datetime import UTC, datetime

from sqlalchemy import JSON, CheckConstraint, DateTime, Enum, Index, Integer, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from mlscheduler.db import Base


class JobStatus(enum.StrEnum):
    QUEUED = "queued"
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

    __mapper_args__ = {"version_id_col": version}
