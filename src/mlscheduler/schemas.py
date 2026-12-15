from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from mlscheduler.models import JobStatus, WorkloadKind


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Resources(StrictModel):
    cpu: int = Field(default=1, ge=1, le=64)
    memory_mb: int = Field(default=512, ge=64, le=262144)
    gpu: int = Field(default=0, ge=0, le=8)


class InferenceParameters(StrictModel):
    batch_size: int = Field(default=32, ge=1, le=1024)
    iterations: int = Field(default=10, ge=1, le=1000)
    seed: int = Field(default=0, ge=0, le=2**31 - 1)


class TrainingParameters(StrictModel):
    samples: int = Field(default=256, ge=32, le=8192)
    epochs: int = Field(default=3, ge=1, le=100)
    seed: int = Field(default=0, ge=0, le=2**31 - 1)


class InferenceJob(StrictModel):
    kind: Literal["inference"]
    parameters: InferenceParameters = Field(default_factory=InferenceParameters)
    resources: Resources = Field(default_factory=Resources)
    priority: int = Field(default=0, ge=0, le=100)
    max_attempts: int = Field(default=3, ge=1, le=5)


class TrainingJob(StrictModel):
    kind: Literal["training"]
    parameters: TrainingParameters = Field(default_factory=TrainingParameters)
    resources: Resources = Field(default_factory=Resources)
    priority: int = Field(default=0, ge=0, le=100)
    max_attempts: int = Field(default=3, ge=1, le=5)


JobSubmission = Annotated[InferenceJob | TrainingJob, Field(discriminator="kind")]


class JobView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    kind: WorkloadKind
    status: JobStatus
    parameters: dict
    cpu: int
    memory_mb: int
    gpu: int
    priority: int
    created_at: datetime
    updated_at: datetime
    version: int
    error: str | None
    worker_id: UUID | None
    assigned_at: datetime | None
    started_at: datetime | None
    finished_at: datetime | None
    result: dict | None
    max_attempts: int
    attempt_count: int
    next_eligible_at: datetime | None


class WorkerRegistration(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: UUID
    name: str = Field(min_length=1, max_length=128)
    cpu: int = Field(ge=1, le=64, strict=True)
    memory_mb: int = Field(ge=64, le=262144, strict=True)
    max_jobs: int = Field(ge=1, le=64, strict=True)


class WorkerView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    name: str
    cpu: int
    memory_mb: int
    max_jobs: int
    accepting: bool
    reserved_cpu: int
    reserved_memory_mb: int
    reserved_jobs: int
    reported_rss_mb: int
    registered_at: datetime
    last_report_at: datetime | None
    last_heartbeat_at: datetime | None
    expires_at: datetime | None
    retired: bool
    heartbeat_sequence: int


class ResourceReport(StrictModel):
    rss_mb: int = Field(ge=0, le=1048576)


class Assignment(JobView):
    assignment_token: UUID


class Heartbeat(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sequence: int = Field(ge=1, strict=True)
    active_tokens: list[UUID] = Field(default_factory=list, max_length=64)
    rss_mb: int = Field(ge=0, le=1048576, strict=True)


class AttemptView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    number: int
    worker_id: UUID
    status: str
    assigned_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    lease_expires_at: datetime
    error: str | None


class ExecutionResult(StrictModel):
    workload: Literal["inference", "training"]
    device: Literal["cpu"]
    hostname: str = Field(min_length=1, max_length=128)
    pid: int = Field(ge=1)
    torch_version: str = Field(max_length=64)
    duration_seconds: float = Field(ge=0, allow_inf_nan=False)
    execution_started_unix: float = Field(ge=0, allow_inf_nan=False)
    execution_finished_unix: float = Field(ge=0, allow_inf_nan=False)
    initial_loss: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    final_loss: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    checksum: float | None = Field(default=None, allow_inf_nan=False)


class Completion(BaseModel):
    model_config = ConfigDict(extra="forbid")
    assignment_token: UUID
    outcome: Literal["succeeded", "failed", "cancelled"]
    result: ExecutionResult | None = None
    error: str | None = Field(default=None, min_length=1, max_length=2048)
    retryable: bool = Field(default=False, strict=True)

    @model_validator(mode="after")
    def consistent_outcome(self):
        if self.outcome == "succeeded" and (self.result is None or self.error is not None):
            raise ValueError("Success requires a result and no error")
        if self.outcome == "failed" and (self.error is None or self.result is not None):
            raise ValueError("Failure requires an error and no result")
        if self.outcome == "cancelled" and (self.result is not None or self.error is not None):
            raise ValueError("Cancellation has neither result nor error")
        if self.retryable and self.outcome != "failed":
            raise ValueError("Only failed execution can request retry")
        return self
