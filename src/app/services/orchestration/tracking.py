"""Tracking of pipeline runs: the TrackingRepository protocol and its in-memory implementation.

Storage layout (shared by every implementation): two item kinds per run_id,
    sk = "RUN"                      -> the pipeline run (status, timestamps...)
    sk = "TASK#<step>#<task>"       -> one item per task of the run

Implementations:
    InMemoryTrackingRepository        (here: tests, TRACKING_BACKEND=memory)
    DynamoDBTrackingRepository        (framework/gateways/aws/dynamodb_tracking_repository.py: AWS)

"Repository" = the object that saves and reads the runs; the orchestrator only knows the protocol,
so it works the same with DynamoDB or in memory.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Protocol

from app.framework.exceptions import NotFoundError
from app.services.orchestration.models import RunStatus

RUN_SK = "RUN"
TASK_SK_PREFIX = "TASK#"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def task_sk(step_name: str, task_name: str) -> str:
    return f"{TASK_SK_PREFIX}{step_name}#{task_name}"


class TrackingRepository(Protocol):
    def create_run(self, run: dict[str, Any], tasks: list[dict[str, Any]]) -> None: ...
    def update_run(self, run_id: str, **fields: Any) -> None: ...
    def update_task(self, run_id: str, step_name: str, task_name: str, **fields: Any) -> None: ...
    def get_run(self, run_id: str) -> dict[str, Any]: ...
    def get_tasks(self, run_id: str) -> list[dict[str, Any]]: ...
    def list_runs(self, pipeline_name: str, limit: int = 20) -> list[dict[str, Any]]: ...
    def has_active_run(self, pipeline_name: str) -> bool: ...


class InMemoryTrackingRepository:
    """Dict-backed implementation (tests, local dev with TRACKING_BACKEND=memory)."""

    def __init__(self) -> None:
        self._items: dict[tuple[str, str], dict[str, Any]] = {}

    def create_run(self, run: dict[str, Any], tasks: list[dict[str, Any]]) -> None:
        self._items[(run["run_id"], RUN_SK)] = dict(run, sk=RUN_SK)
        for task in tasks:
            sk = task_sk(task["step_name"], task["task_name"])
            self._items[(run["run_id"], sk)] = dict(task, sk=sk)

    def update_run(self, run_id: str, **fields: Any) -> None:
        self._items[(run_id, RUN_SK)].update(fields)

    def update_task(self, run_id: str, step_name: str, task_name: str, **fields: Any) -> None:
        self._items[(run_id, task_sk(step_name, task_name))].update(fields)

    def get_run(self, run_id: str) -> dict[str, Any]:
        try:
            return dict(self._items[(run_id, RUN_SK)])
        except KeyError:
            raise NotFoundError(f"run '{run_id}' not found") from None

    def get_tasks(self, run_id: str) -> list[dict[str, Any]]:
        return [dict(item) for (rid, sk), item in self._items.items()
                if rid == run_id and sk.startswith(TASK_SK_PREFIX)]

    def list_runs(self, pipeline_name: str, limit: int = 20) -> list[dict[str, Any]]:
        runs = [dict(item) for (_, sk), item in self._items.items()
                if sk == RUN_SK and item["pipeline_name"] == pipeline_name]
        runs.sort(key=lambda run: run["started_at"], reverse=True)
        return runs[:limit]

    def has_active_run(self, pipeline_name: str) -> bool:
        return any(not RunStatus(run["status"]).is_terminal for run in self.list_runs(pipeline_name, limit=1000))
