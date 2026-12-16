"""Unit tests for the task executors with fake Databricks / Lambda clients."""

import json

from app.framework.gateways.aws.kinesis_client import PublishResult
from app.framework.gateways.aws.lambda_client import LambdaClient
from app.framework.gateways.databricks.jobs_client import DatabricksClient
from app.services.events.publisher import EventPublisher
from app.services.events.service import DomainEventsService
from app.services.orchestration.executors import (
    DatabricksJobExecutor,
    EventsExecutor,
    LambdaExecutor,
    TaskContext,
    run_safely,
)
from app.services.orchestration.models import DatabricksJobTask, EventsTask, LambdaTask, RunStatus
from tests.fakes import FakeDatabricksHttp, FakeLambdaBoto

CONTEXT = TaskContext(run_id="run-1", call_id="call-1", timeout_s=3600)


def test_databricks_executor_resolves_name_polls_until_terminated():
    http = FakeDatabricksHttp(states=[
        {"life_cycle_state": "PENDING"},
        {"life_cycle_state": "RUNNING"},
        {"life_cycle_state": "TERMINATED", "result_state": "SUCCESS"},
    ])
    sleeps: list[float] = []
    executor = DatabricksJobExecutor(DatabricksClient("https://dbx", "tok", http_client=http),
                                     poll_interval_s=15, sleep=sleeps.append)
    started: list[dict] = []

    task = DatabricksJobTask(name="ingest", job_name="energy_bronze", parameters={"date": "2026-11-09"})
    outcome = executor.run(task, CONTEXT, started.append)

    assert outcome.status is RunStatus.SUCCESS
    assert outcome.external_ref == "5001"
    assert outcome.run_page_url == "https://dbx/run/5001"
    assert started[0]["external_ref"] == "5001"
    assert sleeps == [15, 15]
    assert http.calls_to("/run-now")[0]["json"] == {"job_id": 77, "job_parameters": {"date": "2026-11-09"}}


def test_databricks_executor_cancels_the_run_on_timeout():
    http = FakeDatabricksHttp(states=[{"life_cycle_state": "RUNNING"}])
    executor = DatabricksJobExecutor(DatabricksClient("https://dbx", "tok", http_client=http),
                                     poll_interval_s=0, sleep=lambda s: None)
    no_time = TaskContext(run_id="run-1", call_id="call-1", timeout_s=0)

    outcome = executor.run(DatabricksJobTask(name="x", job_id=77), no_time, lambda f: None)

    assert outcome.status is RunStatus.TIMEOUT
    assert http.calls_to("/runs/cancel") == [{"json": {"run_id": 5001}}]


def test_databricks_executor_reports_failed_runs():
    http = FakeDatabricksHttp(states=[{"life_cycle_state": "TERMINATED", "result_state": "FAILED",
                                       "state_message": "Task failed"}])
    executor = DatabricksJobExecutor(DatabricksClient("https://dbx", "tok", http_client=http),
                                     poll_interval_s=0, sleep=lambda s: None)

    outcome = executor.run(DatabricksJobTask(name="x", job_id=77), CONTEXT, lambda f: None)

    assert outcome.status is RunStatus.FAILED
    assert outcome.message == "Task failed"


def test_lambda_executor_passes_run_and_call_id():
    boto = FakeLambdaBoto({"generated": 50})
    executor = LambdaExecutor(LambdaClient(region="eu-west-1", boto_client=boto))

    outcome = executor.run(LambdaTask(name="gen", function_name="fn", payload={"count": 50}), CONTEXT, lambda f: None)

    assert outcome.status is RunStatus.SUCCESS
    assert outcome.result == {"generated": 50}
    assert json.loads(boto.last_call["Payload"]) == {"count": 50, "run_id": "run-1", "call_id": "call-1"}


def test_lambda_executor_reports_function_errors():
    boto = FakeLambdaBoto({"errorMessage": "count must be >= 1"}, function_error="Unhandled")
    executor = LambdaExecutor(LambdaClient(region="eu-west-1", boto_client=boto))

    outcome = executor.run(LambdaTask(name="gen", function_name="fn"), CONTEXT, lambda f: None)

    assert outcome.status is RunStatus.FAILED
    assert "count must be >= 1" in outcome.message


class FakeKinesis:
    stream_name = "stream-test"

    def __init__(self, failed: int = 0) -> None:
        self.records: list[dict] = []
        self.failed = failed

    def publish(self, records, partition_key=None) -> PublishResult:
        self.records.extend(records)
        return PublishResult(sent=len(records) - self.failed, failed=self.failed)


def test_events_executor_generates_and_publishes_with_the_call_id():
    kinesis = FakeKinesis()
    executor = EventsExecutor(DomainEventsService(), EventPublisher(kinesis))
    task = EventsTask(name="gen", domain="mobility", count=3, types=["mobility.trip.scheduled"], seed=1)

    outcome = executor.run(task, CONTEXT, lambda f: None)

    assert outcome.status is RunStatus.SUCCESS
    assert outcome.result["published_by_type"] == {"mobility.trip.scheduled": 3}
    assert outcome.result["sent"] == 3
    assert {r["call_id"] for r in kinesis.records} == {"call-1"}


def test_events_executor_fails_when_kinesis_rejects_records():
    executor = EventsExecutor(DomainEventsService(), EventPublisher(FakeKinesis(failed=2)))

    outcome = executor.run(EventsTask(name="gen", domain="energy", count=5, types=["energy.measurement"]),
                           CONTEXT, lambda f: None)

    assert outcome.status is RunStatus.FAILED
    assert "2 of 5" in outcome.message


def test_events_task_with_unknown_domain_fails_the_task():
    executor = EventsExecutor(DomainEventsService(), EventPublisher(FakeKinesis()))

    outcome = run_safely(executor, EventsTask(name="gen", domain="nope"), CONTEXT, lambda f: None)

    assert outcome.status is RunStatus.FAILED
    assert "nope" in outcome.message
