"""Client for the Databricks Jobs API (REST 2.1): the only code that talks to Databricks.

Used by both the Databricks service (direct actions from the API) and the orchestrator's
DatabricksJobExecutor (pipeline tasks), so both behave the same way.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx

from app.framework.exceptions import ExternalServiceError, NotFoundError

TERMINAL_STATES = {"TERMINATED", "SKIPPED", "INTERNAL_ERROR"}


@dataclass(frozen=True, slots=True)
class DatabricksRun:
    """State of a job run, as returned by runs/get."""

    run_id: int
    job_id: int | None
    life_cycle_state: str | None      # PENDING, RUNNING, TERMINATING, TERMINATED, SKIPPED, INTERNAL_ERROR
    result_state: str | None          # SUCCESS, FAILED, CANCELED, TIMEDOUT... (once terminated)
    state_message: str | None
    run_page_url: str | None

    @property
    def is_terminal(self) -> bool:
        return self.life_cycle_state in TERMINAL_STATES

    @property
    def succeeded(self) -> bool:
        return self.is_terminal and self.result_state == "SUCCESS"

    @classmethod
    def from_api(cls, run_id: int, body: dict[str, Any]) -> DatabricksRun:
        state = body.get("state", {})
        return cls(
            run_id=run_id,
            job_id=body.get("job_id"),
            life_cycle_state=state.get("life_cycle_state"),
            result_state=state.get("result_state"),
            state_message=state.get("state_message"),
            run_page_url=body.get("run_page_url"),
        )


class DatabricksClient:
    def __init__(self, host: str, token: str, timeout_s: float = 30.0,
                 http_client: httpx.Client | None = None) -> None:
        self._http = http_client or httpx.Client(
            base_url=host.rstrip("/"),
            headers={"Authorization": f"Bearer {token}"},
            timeout=timeout_s,
        )

    def find_job_id(self, job_name: str) -> int:
        """Resolve a job name (as shown in the UI) to its job_id. Names must be unique."""
        response = self._request("GET", "/api/2.1/jobs/list", params={"name": job_name, "limit": 25})
        matches = [job for job in response.get("jobs", []) if job.get("settings", {}).get("name") == job_name]
        if not matches:
            raise NotFoundError(f"Databricks job '{job_name}' not found")
        if len(matches) > 1:
            raise ExternalServiceError(f"Databricks job name '{job_name}' is ambiguous ({len(matches)} jobs)")
        return int(matches[0]["job_id"])

    def run_now(self, job_id: int, job_parameters: dict[str, str] | None = None) -> int:
        """Trigger an existing job; returns the run_id."""
        body: dict[str, Any] = {"job_id": job_id}
        if job_parameters:
            body["job_parameters"] = job_parameters
        return int(self._request("POST", "/api/2.1/jobs/run-now", json=body)["run_id"])

    def get_run(self, run_id: int) -> DatabricksRun:
        return DatabricksRun.from_api(run_id, self._request("GET", "/api/2.1/jobs/runs/get", params={"run_id": run_id}))

    def cancel_run(self, run_id: int) -> None:
        """Ask Databricks to stop the run (asynchronous: the run goes TERMINATING, then TERMINATED)."""
        self._request("POST", "/api/2.1/jobs/runs/cancel", json={"run_id": run_id})

    def repair_run(self, run_id: int) -> int:
        """Re-run the failed tasks of a terminated run, in the same run_id; returns the repair_id."""
        body: dict[str, Any] = {"run_id": run_id, "rerun_all_failed_tasks": True}
        # A run that was already repaired needs the id of its latest repair
        history = self._request("GET", "/api/2.1/jobs/runs/get",
                                params={"run_id": run_id, "include_history": "true"}).get("repair_history", [])
        repairs = [entry["id"] for entry in history if entry.get("type") == "REPAIR" and "id" in entry]
        if repairs:
            body["latest_repair_id"] = repairs[-1]
        return int(self._request("POST", "/api/2.1/jobs/runs/repair", json=body)["repair_id"])

    def _request(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        try:
            response = self._http.request(method, path, **kwargs)
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise ExternalServiceError(
                f"Databricks {method} {path} -> {exc.response.status_code}: {exc.response.text}"
            ) from exc
        except httpx.HTTPError as exc:
            raise ExternalServiceError(f"Databricks unreachable ({method} {path}): {exc}") from exc
        return response.json() if response.content else {}
