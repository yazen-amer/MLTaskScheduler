from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="MLS_", extra="ignore")

    database_url: str = "postgresql+psycopg://scheduler:scheduler@localhost:55432/scheduler"
