"""Request/response models of the /databricks endpoints."""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.framework.gateways.databricks.jobs_client import DatabricksRun


class RunJobRequest(BaseModel):
    job_parameters: dict[str, str] = Field(default_factory=dict, description="Parameters passed to the job")


class RunJobResponse(BaseModel):
    job_id: int
    run_id: int


class RunStatusResponse(BaseModel):
    run_id: int
    job_id: int | None = None
    life_cycle_state: str | None = None    # PENDING, RUNNING, TERMINATING, TERMINATED...
    result_state: str | None = None        # SUCCESS, FAILED, CANCELED... (once terminated)
    state_message: str | None = None
    run_page_url: str | None = None

    @classmethod
    def from_run(cls, run: DatabricksRun) -> RunStatusResponse:
        return cls(run_id=run.run_id, job_id=run.job_id, life_cycle_state=run.life_cycle_state,
                   result_state=run.result_state, state_message=run.state_message, run_page_url=run.run_page_url)


class RerunResponse(BaseModel):
    run_id: int = Field(description="Same run: the failed tasks are re-run inside it")
    repair_id: int
