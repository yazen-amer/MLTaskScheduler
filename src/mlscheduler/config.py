from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from mlscheduler.policies import Strategy


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="MLS_", extra="ignore", hide_input_in_errors=True)

    database_url: str = "postgresql+psycopg://scheduler:scheduler@localhost:55432/scheduler"
    cluster_token: str = Field(default="local-development-cluster-token", min_length=16, repr=False)
    api_url: str = "http://127.0.0.1:8000"
    poll_interval: float = Field(default=0.25, ge=0.05, le=30)
    scheduling_strategy: Strategy = Strategy.FIFO
    worker_cpu: int = Field(default=2, ge=1, le=64)
    worker_memory_mb: int = Field(default=1024, ge=64, le=262144)
    worker_concurrency: int = Field(default=2, ge=1, le=64)
    # Benchmark/lab injection only; normal restarts always generate a fresh incarnation.
    worker_id: UUID | None = None
    execution_start_method: Literal["spawn", "forkserver"] = "spawn"
    worker_timeout_seconds: int = Field(default=30, ge=6, le=600)
    job_lease_seconds: int = Field(default=30, ge=6, le=600)
    retry_backoff_seconds: float = Field(default=1, ge=0, le=30)
    heartbeat_interval_seconds: float = Field(default=1, ge=0.1, le=2)
    execution_timeout_seconds: int = Field(default=120, ge=5, le=3600)
    public_api_token: str | None = Field(default=None, min_length=32, repr=False)
    max_request_bytes: int = Field(default=16384, ge=1024, le=1048576)
    database_pool_timeout_seconds: int = Field(default=3, ge=1, le=30)
    database_statement_timeout_ms: int = Field(default=5000, ge=500, le=60000)
    database_lock_timeout_ms: int = Field(default=2000, ge=100, le=30000)

    @field_validator("public_api_token", mode="before")
    @classmethod
    def empty_public_token(cls, value):
        return None if value == "" else value

    @model_validator(mode="after")
    def separate_tokens(self):
        if self.public_api_token is not None and self.public_api_token == self.cluster_token:
            raise ValueError("Public and cluster tokens must differ")
        return self

    @field_validator("api_url")
    @classmethod
    def validate_api_url(cls, value):
        url = urlsplit(value)
        if (
            url.scheme not in ("http", "https")
            or not url.hostname
            or url.username
            or url.password
            or url.query
            or url.fragment
        ):
            raise ValueError("API URL needs http(s), a host, and no credentials/query/fragment")
        return value.rstrip("/")
