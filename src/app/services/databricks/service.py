"""Direct actions on Databricks jobs: run by id or by name, follow, cancel, rerun the failed tasks."""

from __future__ import annotations

import logging
from dataclasses import dataclass

from app.framework.exceptions import ConflictError
from app.framework.gateways.databricks.jobs_client import DatabricksClient, DatabricksRun

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class JobRunStarted:
    job_id: int
    run_id: int


@dataclass(frozen=True, slots=True)
class RerunStarted:
    run_id: int        # same run: Databricks re-runs the failed tasks inside it
    repair_id: int


class DatabricksJobsService:
    def __init__(self, client: DatabricksClient) -> None:
        self._client = client

    def run_job_by_id(self, job_id: int, job_parameters: dict[str, str] | None = None) -> JobRunStarted:
        run_id = self._client.run_now(job_id, job_parameters)
        logger.info("Databricks job %s started: run %s", job_id, run_id)
        return JobRunStarted(job_id=job_id, run_id=run_id)

    def run_job_by_name(self, job_name: str, job_parameters: dict[str, str] | None = None) -> JobRunStarted:
        return self.run_job_by_id(self._client.find_job_id(job_name), job_parameters)

    def get_run(self, run_id: int) -> DatabricksRun:
        return self._client.get_run(run_id)

    def cancel_run(self, run_id: int) -> DatabricksRun:
        """Stop a run that is still active. Returns its state right after the request."""
        run = self._client.get_run(run_id)
        if run.is_terminal:
            raise ConflictError(f"Databricks run {run_id} is already finished ({run.result_state})")
        self._client.cancel_run(run_id)
        logger.info("Databricks run %s cancel requested", run_id)
        return self._client.get_run(run_id)

    def rerun(self, run_id: int) -> RerunStarted:
        """Re-run the failed tasks of a finished run (Databricks 'repair run')."""
        run = self._client.get_run(run_id)
        if not run.is_terminal:
            raise ConflictError(f"Databricks run {run_id} is still {run.life_cycle_state}: wait or cancel it first")
        if run.succeeded:
            raise ConflictError(f"Databricks run {run_id} succeeded: nothing to rerun")
        repair_id = self._client.repair_run(run_id)
        logger.info("Databricks run %s rerun requested: repair %s", run_id, repair_id)
        return RerunStarted(run_id=run_id, repair_id=repair_id)
