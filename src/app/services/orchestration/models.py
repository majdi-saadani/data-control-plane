"""Pipeline definitions: what the orchestrator executes.

A pipeline is an ordered list of steps (e.g. generate -> bronze -> silver -> gold).
Steps run one after the other; a step starts only when the previous one succeeded.
Inside a step, tasks run either in parallel or sequentially (`mode`).
Definitions are loaded from the `pipelines/` folder: one YAML file per pipeline (see pipelines/README.md).
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ExecutionMode(StrEnum):
    SEQUENTIAL = "sequential"
    PARALLEL = "parallel"


class RunStatus(StrEnum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    SUCCESS = "SUCCESS"
    FAILED = "FAILED"
    SKIPPED = "SKIPPED"   # step not executed because a previous step failed
    TIMEOUT = "TIMEOUT"

    @property
    def is_terminal(self) -> bool:
        return self in {RunStatus.SUCCESS, RunStatus.FAILED, RunStatus.SKIPPED, RunStatus.TIMEOUT}


class DatabricksJobTask(BaseModel):
    """Runs an existing Databricks job, referenced by name or id."""

    type: Literal["databricks_job"] = "databricks_job"
    name: str
    job_name: str | None = Field(default=None, description="Job name as shown in the Databricks UI")
    job_id: int | None = Field(default=None, description="Job id (takes precedence over job_name)")
    parameters: dict[str, str] = Field(default_factory=dict, description="job_parameters passed to run-now")
    timeout_minutes: int | None = None

    @model_validator(mode="after")
    def _job_reference_required(self) -> DatabricksJobTask:
        if self.job_id is None and not self.job_name:
            raise ValueError(f"task '{self.name}': either job_name or job_id is required")
        return self


class LambdaTask(BaseModel):
    """Invokes an AWS Lambda function synchronously and waits for its result."""

    type: Literal["lambda"] = "lambda"
    name: str
    function_name: str
    payload: dict[str, Any] = Field(default_factory=dict)
    timeout_minutes: int | None = None


class EventsTask(BaseModel):
    """Generates events of a domain and publishes them to Kinesis (same service as POST /events/<domain>)."""

    type: Literal["events"] = "events"
    name: str
    domain: str = Field(description="Event domain, e.g. energy or mobility (see GET /events/catalog)")
    count: int = Field(default=10, ge=1, description="Entities to generate (contracts, trips...), capped per domain")
    types: list[str] | None = Field(default=None, description="Event types to publish (None = every type)")
    seed: int | None = None
    inject_anomalies: bool = False
    timeout_minutes: int | None = None


Task = Annotated[DatabricksJobTask | LambdaTask | EventsTask, Field(discriminator="type")]


class Step(BaseModel):
    name: str
    mode: ExecutionMode = ExecutionMode.SEQUENTIAL
    tasks: list[Task] = Field(min_length=1)

    @model_validator(mode="after")
    def _unique_task_names(self) -> Step:
        names = [task.name for task in self.tasks]
        if len(names) != len(set(names)):
            raise ValueError(f"step '{self.name}': task names must be unique")
        return self


class Pipeline(BaseModel):
    """One pipeline = one YAML file; its name is the file name."""

    model_config = ConfigDict(extra="forbid")   # a typo in the YAML (e.g. `step:`) fails at startup

    name: str
    description: str = ""
    # AWS cron expression, e.g. "cron(0 6 ? * MON *)". Informational for now: no scheduler is deployed
    schedule: str | None = None
    steps: list[Step] = Field(min_length=1)

    @model_validator(mode="after")
    def _unique_step_names(self) -> Pipeline:
        names = [step.name for step in self.steps]
        if len(names) != len(set(names)):
            raise ValueError(f"pipeline '{self.name}': step names must be unique")
        return self
