"""FastAPI endpoint tests: services are replaced by fakes (no AWS/Databricks calls)."""

import pytest
from fastapi.testclient import TestClient

from app.api.dependencies import (
    get_databricks_service,
    get_event_publisher,
    get_lambda_service,
    get_orchestrator,
    get_pipeline_registry,
)
from app.framework.config import Settings, get_settings
from app.framework.gateways.aws.kinesis_client import PublishResult, default_partition_key
from app.framework.gateways.aws.lambda_client import LambdaClient
from app.framework.gateways.databricks.jobs_client import DatabricksClient
from app.main import app
from app.services.databricks.service import DatabricksJobsService
from app.services.events import GENERATORS
from app.services.events.publisher import EventPublisher
from app.services.events.service import DomainEventsService
from app.services.lambdas.service import LambdaService
from app.services.orchestration.executors import EventsExecutor, TaskOutcome
from app.services.orchestration.models import RunStatus
from app.services.orchestration.orchestrator import PipelineOrchestrator
from app.services.orchestration.registry import PipelineRegistry
from app.services.orchestration.tracking import InMemoryTrackingRepository
from tests.fakes import FakeDatabricksHttp, FakeLambdaBoto


class FakeKinesis:
    stream_name = "energy-sensor-events-test"

    def __init__(self) -> None:
        self.published: list[dict] = []
        self.partition_keys: list[str] = []

    def publish(self, records: list[dict], partition_key=None) -> PublishResult:
        # Same default as KinesisClient (data.sensor_id): a missing key raises KeyError like in AWS
        key = partition_key or default_partition_key
        self.partition_keys.extend(key(record) for record in records)
        self.published.extend(records)
        return PublishResult(sent=len(records), failed=0)


class AlwaysSucceeds:
    def run(self, task, context, on_started) -> TaskOutcome:
        return TaskOutcome(status=RunStatus.SUCCESS, external_ref="ref-1")


@pytest.fixture
def kinesis() -> FakeKinesis:
    return FakeKinesis()


@pytest.fixture
def orchestrator() -> PipelineOrchestrator:
    registry = PipelineRegistry.from_directory("pipelines")
    executors = {"events": AlwaysSucceeds(), "lambda": AlwaysSucceeds(), "databricks_job": AlwaysSucceeds()}
    return PipelineOrchestrator(registry, InMemoryTrackingRepository(), executors)


@pytest.fixture
def client(kinesis, orchestrator):
    # Domain generation needs no override (no AWS); only the publisher gets the fake Kinesis
    app.dependency_overrides[get_event_publisher] = lambda: EventPublisher(kinesis)
    app.dependency_overrides[get_pipeline_registry] = lambda: PipelineRegistry.from_directory("pipelines")
    app.dependency_overrides[get_orchestrator] = lambda: orchestrator
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_health(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_request_id_header_is_propagated(client):
    response = client.get("/health", headers={"X-Request-ID": "abc-123"})
    assert response.headers["X-Request-ID"] == "abc-123"


def test_sensor_measurements_with_anomalies_keep_the_consumer_contract(client, kinesis):
    response = client.post(
        "/events/energy",
        json={"count": 20, "seed": 42, "types": ["energy.measurement"], "inject_anomalies": True},
        headers={"X-Request-ID": "call-42"},
    )

    assert response.status_code == 200
    assert response.json()["generated_by_type"] == {"energy.measurement": 20}
    assert len(kinesis.published) == 20
    data = [e["data"] for e in kinesis.published]
    assert len({d["event_id"] for d in data}) < 20                   # duplicates injected
    assert any(d["measurements"]["power_kw"] < 0 for d in data)      # negative readings injected
    # Envelope + data contract expected by the consumer Lambda
    envelope = kinesis.published[0]
    assert envelope["call_id"] == "call-42"
    assert envelope["type"] == "energy.measurement"
    assert envelope["emitted_at"].endswith("Z")
    assert {"event_id", "sensor_id", "timestamp", "measurements"} <= envelope["data"].keys()
    assert kinesis.partition_keys == [d["sensor_id"] for d in data]


def test_send_events_route_no_longer_exists(client):
    assert client.post("/events/send", json={"count": 1}).status_code in (404, 405)


def test_one_route_per_registered_domain(client):
    paths = client.get("/openapi.json").json()["paths"]
    for domain in GENERATORS:
        assert "post" in paths[f"/events/{domain}"]


def test_send_energy_events_publishes_every_type_with_its_partition_key(client, kinesis):
    response = client.post("/events/energy", json={"count": 20, "seed": 1}, headers={"X-Request-ID": "call-energy"})

    assert response.status_code == 200
    body = response.json()
    assert body["call_id"] == "call-energy"
    assert body["domain"] == "energy"
    assert body["generated_by_type"]["energy.contract.user"] == 20
    assert body["generated_by_type"]["energy.usage.consumption"] == 7 * body["generated_by_type"]["energy.invoice.issued"]
    assert body["generated"] == body["sent"] == len(kinesis.published) == sum(body["generated_by_type"].values())
    assert {e["call_id"] for e in kinesis.published} == {"call-energy"}
    assert all(e["type"].startswith("energy.") and e["emitted_at"].endswith("Z") for e in kinesis.published)
    # Partition key = the field named by each model (contract_id, meter_id, customer_id...)
    usage = next(i for i, e in enumerate(kinesis.published) if e["type"] == "energy.usage.consumption")
    assert kinesis.partition_keys[usage] == kinesis.published[usage]["data"]["meter_id"]
    contract = next(i for i, e in enumerate(kinesis.published) if e["type"] == "energy.contract.user")
    assert kinesis.partition_keys[contract] == kinesis.published[contract]["data"]["contract_id"]


def test_send_mobility_events_filtered_by_types(client, kinesis):
    response = client.post(
        "/events/mobility",
        json={"count": 5, "seed": 3, "types": ["mobility.trip.scheduled", "mobility.train.position"]},
        headers={"X-Request-ID": "call-mob"},
    )

    assert response.status_code == 200
    body = response.json()
    assert set(body["generated_by_type"]) <= {"mobility.trip.scheduled", "mobility.train.position"}
    assert body["generated_by_type"]["mobility.trip.scheduled"] == 5
    assert {e["type"] for e in kinesis.published} <= {"mobility.trip.scheduled", "mobility.train.position"}
    assert all(e["call_id"] == "call-mob" for e in kinesis.published)
    # The published positions belong to the published trips (every function ran)
    trips = {e["data"]["trip_id"] for e in kinesis.published if e["type"] == "mobility.trip.scheduled"}
    positions = [e for e in kinesis.published if e["type"] == "mobility.train.position"]
    assert all(p["data"]["trip_id"] in trips for p in positions)
    assert kinesis.partition_keys == [e["data"]["train_id"] for e in kinesis.published]


def test_domain_events_dry_run_does_not_publish(client, kinesis):
    response = client.post("/events/energy", json={"count": 3, "dry_run": True})

    assert response.status_code == 200
    assert response.json()["generated"] > 0
    assert response.json()["sent"] == 0
    assert kinesis.published == []


def test_domain_events_unknown_or_foreign_type_returns_404(client):
    unknown = client.post("/events/energy", json={"types": ["energy.nope"]})
    foreign = client.post("/events/energy", json={"types": ["mobility.trip.completed"]})

    assert unknown.status_code == 404
    assert foreign.status_code == 404
    assert "energy.contract.user" in foreign.json()["detail"]


@pytest.mark.parametrize("domain", ["energy", "mobility"])
def test_domain_events_max_count_stays_under_5000_records(client, domain):
    catalog = {d["domain"]: d for d in client.get("/events/catalog").json()}
    max_count = catalog[domain]["max_count"]

    at_max = client.post(f"/events/{domain}", json={"count": max_count, "dry_run": True})
    above = client.post(f"/events/{domain}", json={"count": max_count + 1, "dry_run": True})

    assert at_max.status_code == 200
    assert at_max.json()["generated"] < 5000
    assert above.status_code == 422
    assert client.post(f"/events/{domain}", json={"count": 0}).status_code == 422


def test_events_catalog(client):
    response = client.get("/events/catalog")

    assert response.status_code == 200
    catalog = {d["domain"]: d for d in response.json()}
    assert set(catalog) == {"energy", "mobility"}
    assert catalog["energy"]["route"] == "/events/energy"
    contract = next(t for t in catalog["energy"]["types"] if t["type"] == "energy.contract.user")
    assert contract["partition_key"] == "contract_id"
    assert {"contract_id", "customer_id", "meter_id", "location_id"} <= contract["json_schema"]["properties"].keys()
    assert len(catalog["mobility"]["types"]) == 10


def use_databricks(http: FakeDatabricksHttp) -> FakeDatabricksHttp:
    service = DatabricksJobsService(DatabricksClient("https://dbx", "tok", http_client=http))
    app.dependency_overrides[get_databricks_service] = lambda: service
    return http


def test_run_databricks_job_by_id(client):
    http = use_databricks(FakeDatabricksHttp())

    response = client.post("/databricks/jobs/123/run", json={"job_parameters": {"date": "2026-11-03"}})

    assert response.status_code == 202
    assert response.json() == {"job_id": 123, "run_id": 5001}
    assert http.calls_to("/run-now")[0]["json"] == {"job_id": 123, "job_parameters": {"date": "2026-11-03"}}


def test_run_databricks_job_by_name(client):
    use_databricks(FakeDatabricksHttp(jobs={"tester-control-plan": 42}))

    response = client.post("/databricks/jobs/by-name/tester-control-plan/run")
    unknown = client.post("/databricks/jobs/by-name/nope/run")

    assert response.status_code == 202
    assert response.json() == {"job_id": 42, "run_id": 5001}
    assert unknown.status_code == 404


def test_get_databricks_run_status(client):
    use_databricks(FakeDatabricksHttp(states=[{"life_cycle_state": "RUNNING"}]))

    response = client.get("/databricks/runs/5001")

    assert response.status_code == 200
    assert response.json()["life_cycle_state"] == "RUNNING"
    assert response.json()["run_page_url"] == "https://dbx/run/5001"


def test_cancel_databricks_run(client):
    use_databricks(FakeDatabricksHttp(states=[{"life_cycle_state": "RUNNING"}]))

    response = client.post("/databricks/runs/5001/cancel")

    assert response.status_code == 202
    assert response.json()["life_cycle_state"] == "TERMINATING"


def test_rerun_databricks_run(client):
    use_databricks(FakeDatabricksHttp(states=[{"life_cycle_state": "TERMINATED", "result_state": "FAILED"}]))
    assert client.post("/databricks/runs/5001/rerun").json() == {"run_id": 5001, "repair_id": 9001}

    use_databricks(FakeDatabricksHttp(states=[{"life_cycle_state": "TERMINATED", "result_state": "SUCCESS"}]))
    assert client.post("/databricks/runs/5001/rerun").status_code == 409


def test_databricks_not_configured_returns_503(client):
    app.dependency_overrides[get_settings] = lambda: Settings(databricks_host=None, databricks_token=None)

    response = client.post("/databricks/jobs/123/run")

    assert response.status_code == 503


def test_list_pipelines_from_config(client):
    response = client.get("/pipelines")

    assert response.status_code == 200
    names = {pipeline["name"] for pipeline in response.json()}
    assert "energy-medallion" in names
    medallion = next(p for p in response.json() if p["name"] == "energy-medallion")
    assert [step["name"] for step in medallion["steps"]] == ["generate", "bronze", "silver", "gold"]


def test_unknown_pipeline_returns_404(client):
    assert client.get("/pipelines/nope").status_code == 404
    assert client.post("/pipelines/nope/run").status_code == 404


def test_run_pipeline_then_follow_it(client):
    started = client.post("/pipelines/generate-only/run", headers={"X-Request-ID": "call-7"})
    assert started.status_code == 202
    assert started.json()["call_id"] == "call-7"
    run_id = started.json()["run_id"]

    # TestClient runs background tasks before returning: the run is already finished
    run = client.get(f"/runs/{run_id}")
    assert run.status_code == 200
    assert run.json()["status"] == "SUCCESS"
    assert run.json()["tasks"][0]["status"] == "SUCCESS"
    assert run.json()["tasks"][0]["external_ref"] == "ref-1"

    listed = client.get("/pipelines/generate-only/runs")
    assert [r["run_id"] for r in listed.json()] == [run_id]


def test_unknown_run_returns_404(client):
    assert client.get("/runs/does-not-exist").status_code == 404


def test_events_pipeline_task_publishes_with_the_run_call_id(kinesis):
    # Real events executor (generation + publisher on the fake Kinesis), no Lambda involved
    registry = PipelineRegistry.from_directory("pipelines")
    executors = {"events": EventsExecutor(DomainEventsService(), EventPublisher(kinesis))}
    orchestrator = PipelineOrchestrator(registry, InMemoryTrackingRepository(), executors)
    app.dependency_overrides[get_orchestrator] = lambda: orchestrator
    try:
        client = TestClient(app)
        run_id = client.post("/pipelines/generate-only/run", headers={"X-Request-ID": "call-pipe"}).json()["run_id"]
        task = client.get(f"/runs/{run_id}").json()["tasks"][0]
    finally:
        app.dependency_overrides.clear()

    assert task["status"] == "SUCCESS"
    assert task["result"]["published_by_type"] == {"energy.measurement": 50}
    assert len(kinesis.published) == task["result"]["sent"] == 50
    assert {e["call_id"] for e in kinesis.published} == {"call-pipe"}
    assert {e["type"] for e in kinesis.published} == {"energy.measurement"}


def use_lambda(boto: FakeLambdaBoto) -> FakeLambdaBoto:
    service = LambdaService(LambdaClient(region="eu-west-1", boto_client=boto))
    app.dependency_overrides[get_lambda_service] = lambda: service
    return boto


def test_invoke_lambda_by_name_waits_for_the_result(client):
    boto = use_lambda(FakeLambdaBoto({"processed": 3}))

    response = client.post("/lambdas/my-fn/invoke", json={"payload": {"day": "2026-12-16"}},
                           headers={"X-Request-ID": "call-lambda"})

    assert response.status_code == 200
    assert response.json() == {"function_name": "my-fn", "call_id": "call-lambda", "request_id": "req-1",
                               "status": "SUCCESS", "function_error": None, "payload": {"processed": 3}}
    assert boto.sent_payload() == {"day": "2026-12-16", "call_id": "call-lambda"}


def test_invoke_lambda_async_returns_202(client):
    use_lambda(FakeLambdaBoto())

    response = client.post("/lambdas/my-fn/invoke", json={"wait": False})

    assert response.status_code == 202
    assert response.json()["status"] == "ACCEPTED"


def test_invoke_lambda_errors(client):
    use_lambda(FakeLambdaBoto({"errorMessage": "bad"}, function_error="Unhandled"))
    assert client.post("/lambdas/my-fn/invoke").json()["status"] == "FAILED"

    use_lambda(FakeLambdaBoto(error_code="ResourceNotFoundException"))
    assert client.post("/lambdas/nope/invoke").status_code == 404

    use_lambda(FakeLambdaBoto(error_code="AccessDeniedException"))
    assert client.post("/lambdas/energy-events-consumer-dev/invoke").status_code == 502
