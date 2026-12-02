from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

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


class TrainingJob(StrictModel):
    kind: Literal["training"]
    parameters: TrainingParameters = Field(default_factory=TrainingParameters)
    resources: Resources = Field(default_factory=Resources)
    priority: int = Field(default=0, ge=0, le=100)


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
