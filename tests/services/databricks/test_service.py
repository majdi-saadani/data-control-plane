"""Databricks service: direct actions on jobs through the same gateway as the orchestrator."""

import pytest

from app.framework.exceptions import ConflictError, NotFoundError
from app.framework.gateways.databricks.jobs_client import DatabricksClient
from app.services.databricks.service import DatabricksJobsService
from tests.fakes import FakeDatabricksHttp

FAILED = {"life_cycle_state": "TERMINATED", "result_state": "FAILED", "state_message": "Task failed"}
SUCCESS = {"life_cycle_state": "TERMINATED", "result_state": "SUCCESS"}


def make_service(http: FakeDatabricksHttp) -> DatabricksJobsService:
    return DatabricksJobsService(DatabricksClient("https://dbx", "tok", http_client=http))


def test_run_by_id_passes_the_parameters():
    http = FakeDatabricksHttp()

    started = make_service(http).run_job_by_id(77, {"date": "2026-12-16"})

    assert (started.job_id, started.run_id) == (77, 5001)
    assert http.calls_to("/run-now")[0]["json"] == {"job_id": 77, "job_parameters": {"date": "2026-12-16"}}


def test_run_by_name_resolves_the_job_id():
    http = FakeDatabricksHttp(jobs={"tester-control-plan": 42})

    started = make_service(http).run_job_by_name("tester-control-plan")

    assert started.job_id == 42
    assert http.calls_to("/run-now")[0]["json"] == {"job_id": 42}


def test_run_by_unknown_name_is_not_found():
    with pytest.raises(NotFoundError):
        make_service(FakeDatabricksHttp(jobs={})).run_job_by_name("nope")


def test_get_run_returns_the_state():
    run = make_service(FakeDatabricksHttp(states=[FAILED])).get_run(5001)

    assert run.is_terminal and not run.succeeded
    assert run.state_message == "Task failed"
    assert run.run_page_url == "https://dbx/run/5001"


def test_cancel_an_active_run():
    http = FakeDatabricksHttp(states=[{"life_cycle_state": "RUNNING"}])

    run = make_service(http).cancel_run(5001)

    assert http.calls_to("/runs/cancel") == [{"json": {"run_id": 5001}}]
    assert run.life_cycle_state == "TERMINATING"


def test_cancel_a_finished_run_is_a_conflict():
    http = FakeDatabricksHttp(states=[SUCCESS])

    with pytest.raises(ConflictError):
        make_service(http).cancel_run(5001)
    assert http.calls_to("/runs/cancel") == []


def test_rerun_repairs_the_failed_tasks_of_the_same_run():
    http = FakeDatabricksHttp(states=[FAILED])

    started = make_service(http).rerun(5001)

    assert (started.run_id, started.repair_id) == (5001, 9001)
    assert http.calls_to("/runs/repair")[0]["json"] == {"run_id": 5001, "rerun_all_failed_tasks": True}


def test_rerun_of_an_already_repaired_run_sends_the_latest_repair_id():
    history = [{"type": "ORIGINAL", "id": 1}, {"type": "REPAIR", "id": 700}, {"type": "REPAIR", "id": 701}]
    http = FakeDatabricksHttp(states=[FAILED], repair_history=history)

    make_service(http).rerun(5001)

    assert http.calls_to("/runs/repair")[0]["json"]["latest_repair_id"] == 701


@pytest.mark.parametrize("state", [{"life_cycle_state": "RUNNING"}, SUCCESS])
def test_rerun_of_a_running_or_successful_run_is_a_conflict(state):
    http = FakeDatabricksHttp(states=[state])

    with pytest.raises(ConflictError):
        make_service(http).rerun(5001)
    assert http.calls_to("/runs/repair") == []
