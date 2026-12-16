"""Fakes shared by several test modules (no network call)."""

import io
import json

from botocore.exceptions import ClientError


class FakeResponse:
    def __init__(self, body: dict) -> None:
        self.content = json.dumps(body).encode()
        self._body = body

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict:
        return self._body


class FakeDatabricksHttp:
    """Just enough of httpx.Client for DatabricksClient.

    `states` are returned one by one by runs/get (the last one is repeated);
    `jobs` maps job names to ids for jobs/list.
    """

    def __init__(self, states: list[dict] | None = None, jobs: dict[str, int] | None = None,
                 repair_history: list[dict] | None = None) -> None:
        self.states = list(states or [{"life_cycle_state": "RUNNING"}])
        self.jobs = {"energy_bronze": 77} if jobs is None else jobs
        self.repair_history = repair_history or []
        self.requests: list[tuple[str, str, dict]] = []

    def request(self, method: str, path: str, **kwargs) -> FakeResponse:
        self.requests.append((method, path, kwargs))
        if path.endswith("/jobs/list"):
            name = kwargs["params"]["name"]
            jobs = [{"job_id": job_id, "settings": {"name": name}} for n, job_id in self.jobs.items() if n == name]
            return FakeResponse({"jobs": jobs} if jobs else {})
        if path.endswith("/run-now"):
            return FakeResponse({"run_id": 5001})
        if path.endswith("/runs/get"):
            if kwargs["params"].get("include_history"):
                return FakeResponse({"state": self.states[0], "repair_history": self.repair_history})
            state = self.states.pop(0) if len(self.states) > 1 else self.states[0]
            return FakeResponse({"job_id": 77, "state": state, "run_page_url": "https://dbx/run/5001"})
        if path.endswith("/runs/cancel"):
            self.states = [{"life_cycle_state": "TERMINATING"}]
            return FakeResponse({})
        if path.endswith("/runs/repair"):
            return FakeResponse({"repair_id": 9001})
        raise AssertionError(f"unexpected Databricks call {method} {path}")

    def calls_to(self, suffix: str) -> list[dict]:
        return [kwargs for _, path, kwargs in self.requests if path.endswith(suffix)]


class FakeLambdaBoto:
    """Just enough of the boto3 Lambda client: invoke (sync and Event), unknown / forbidden functions."""

    def __init__(self, payload: dict | None = None, function_error: str | None = None,
                 error_code: str | None = None) -> None:
        self.payload, self.function_error, self.error_code = payload or {}, function_error, error_code
        self.last_call: dict | None = None

    def invoke(self, **kwargs) -> dict:
        self.last_call = kwargs
        if self.error_code:
            raise ClientError({"Error": {"Code": self.error_code, "Message": "boom"}}, "Invoke")
        if kwargs["InvocationType"] == "Event":
            return {"StatusCode": 202, "Payload": io.BytesIO(b""), "ResponseMetadata": {"RequestId": "req-async"}}
        response = {"StatusCode": 200, "Payload": io.BytesIO(json.dumps(self.payload).encode()),
                    "ResponseMetadata": {"RequestId": "req-1"}}
        if self.function_error:
            response["FunctionError"] = self.function_error
        return response

    def sent_payload(self) -> dict:
        return json.loads(self.last_call["Payload"])
