"""/databricks endpoints: direct actions on Databricks jobs (not recorded as pipeline runs)."""

from fastapi import APIRouter, status

from app.api.dependencies import DatabricksDep
from app.api.models.databricks import RerunResponse, RunJobRequest, RunJobResponse, RunStatusResponse

router = APIRouter(prefix="/databricks", tags=["databricks"])


@router.post("/jobs/{job_id}/run", response_model=RunJobResponse, status_code=status.HTTP_202_ACCEPTED)
def run_job_by_id(job_id: int, service: DatabricksDep, request: RunJobRequest | None = None) -> RunJobResponse:
    """Trigger a Databricks job by its id (asynchronous: returns the run_id to follow)."""
    started = service.run_job_by_id(job_id, request.job_parameters if request else None)
    return RunJobResponse(job_id=started.job_id, run_id=started.run_id)


@router.post("/jobs/by-name/{job_name}/run", response_model=RunJobResponse, status_code=status.HTTP_202_ACCEPTED)
def run_job_by_name(job_name: str, service: DatabricksDep, request: RunJobRequest | None = None) -> RunJobResponse:
    """Trigger a Databricks job by its name, as shown in the Databricks UI (must be unique)."""
    started = service.run_job_by_name(job_name, request.job_parameters if request else None)
    return RunJobResponse(job_id=started.job_id, run_id=started.run_id)


@router.get("/runs/{run_id}", response_model=RunStatusResponse)
def get_run(run_id: int, service: DatabricksDep) -> RunStatusResponse:
    """State of a Databricks run."""
    return RunStatusResponse.from_run(service.get_run(run_id))


@router.post("/runs/{run_id}/cancel", response_model=RunStatusResponse, status_code=status.HTTP_202_ACCEPTED)
def cancel_run(run_id: int, service: DatabricksDep) -> RunStatusResponse:
    """Stop an active run (409 if it is already finished)."""
    return RunStatusResponse.from_run(service.cancel_run(run_id))


@router.post("/runs/{run_id}/rerun", response_model=RerunResponse, status_code=status.HTTP_202_ACCEPTED)
def rerun(run_id: int, service: DatabricksDep) -> RerunResponse:
    """Re-run the failed tasks of a finished run, in the same run_id (409 if running or succeeded)."""
    started = service.rerun(run_id)
    return RerunResponse(run_id=started.run_id, repair_id=started.repair_id)
