"""Lambda service: invoke a function by name through the same gateway as the orchestrator."""

import pytest

from app.framework.exceptions import ExternalServiceError, NotFoundError
from app.framework.gateways.aws.lambda_client import LambdaClient
from app.services.lambdas.service import LambdaService
from tests.fakes import FakeLambdaBoto


def make_service(boto: FakeLambdaBoto) -> LambdaService:
    return LambdaService(LambdaClient(region="eu-west-1", boto_client=boto))


def test_sync_invoke_returns_the_result_and_adds_the_call_id():
    boto = FakeLambdaBoto({"processed": 3})

    result = make_service(boto).invoke("my-fn", {"date": "2026-12-16"}, call_id="call-1")

    assert result.succeeded
    assert result.payload == {"processed": 3}
    assert boto.last_call["InvocationType"] == "RequestResponse"
    assert boto.sent_payload() == {"date": "2026-12-16", "call_id": "call-1"}


def test_async_invoke_does_not_wait():
    boto = FakeLambdaBoto()

    result = make_service(boto).invoke("my-fn", {}, call_id="call-1", wait=False)

    assert boto.last_call["InvocationType"] == "Event"
    assert result.status_code == 202
    assert result.payload is None


def test_function_error_is_reported_not_raised():
    result = make_service(FakeLambdaBoto({"errorMessage": "bad input"}, function_error="Unhandled")).invoke(
        "my-fn", {}, call_id="call-1")

    assert not result.succeeded
    assert result.function_error == "Unhandled"


def test_unknown_function_is_not_found():
    with pytest.raises(NotFoundError, match="my-fn"):
        make_service(FakeLambdaBoto(error_code="ResourceNotFoundException")).invoke("my-fn", {}, call_id="c")


def test_forbidden_function_explains_the_terraform_allowlist():
    with pytest.raises(ExternalServiceError, match="invokable_lambda_names"):
        make_service(FakeLambdaBoto(error_code="AccessDeniedException")).invoke("my-fn", {}, call_id="c")
