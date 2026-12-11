from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from mlscheduler.policies import Strategy


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="MLS_", extra="ignore")

    database_url: str = "postgresql+psycopg://scheduler:scheduler@localhost:55432/scheduler"
    cluster_token: str = Field(default="local-development-cluster-token", min_length=16)
    api_url: str = "http://127.0.0.1:8000"
    poll_interval: float = Field(default=0.25, ge=0.05, le=30)
    scheduling_strategy: Strategy = Strategy.FIFO
    worker_cpu: int = Field(default=2, ge=1, le=64)
    worker_memory_mb: int = Field(default=1024, ge=64, le=262144)
    worker_concurrency: int = Field(default=2, ge=1, le=64)
