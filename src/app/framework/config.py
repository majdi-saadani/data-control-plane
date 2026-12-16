"""Application settings.

Priority, highest first:
1. environment variables (what ECS / Terraform sets in AWS);
2. `.env` at the repo root (your local overrides, git-ignored);
3. `config/<APP_ENV>.env` (shared, versioned values of the environment, never secrets);
4. the defaults below.

APP_ENV selects the environment file (default: dev).
"""

import os
from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

APP_ENV = os.getenv("APP_ENV", "dev")


class Settings(BaseSettings):
    # Later files win: the per-environment file first, then the local .env
    model_config = SettingsConfigDict(env_file=(f"config/{APP_ENV}.env", ".env"), extra="ignore")

    app_env: str = APP_ENV
    app_name: str = "data-control-plane"
    log_level: str = "INFO"

    # AWS / Kinesis
    aws_region: str = "eu-west-1"
    kinesis_stream_name: str = "energy-sensor-events-dev"

    # Databricks (optional: Databricks endpoints return 503 when not configured)
    databricks_host: str | None = None   # e.g. https://dbc-1234abcd-5678.cloud.databricks.com
    databricks_token: str | None = None  # secret: env var only (Secrets Manager in AWS), never in a file
    databricks_timeout_s: float = 30.0

    # Pipeline orchestration
    pipelines_dir: str = "pipelines"       # one YAML file per pipeline
    # "dynamodb" in AWS, "memory" for local development without AWS credentials
    tracking_backend: Literal["dynamodb", "memory"] = "dynamodb"
    tracking_table_name: str = "energy-pipeline-runs-dev"
    poll_interval_s: float = 15.0          # how often a running task is polled
    default_task_timeout_min: int = 60     # per-task timeout when the YAML does not set one

    @property
    def databricks_configured(self) -> bool:
        return bool(self.databricks_host and self.databricks_token)


@lru_cache
def get_settings() -> Settings:
    """Cached settings: read once per process."""
    return Settings()
