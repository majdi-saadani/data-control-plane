"""AWS Lambda client: the only code that invokes Lambdas.

Used by both the Lambda service (POST /lambdas/{function_name}/invoke) and the orchestrator's
LambdaExecutor (pipeline tasks), so both behave the same way.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

import boto3
from botocore.exceptions import BotoCoreError, ClientError

from app.framework.exceptions import ExternalServiceError, NotFoundError


@dataclass(frozen=True, slots=True)
class InvocationResult:
    function_name: str
    request_id: str
    status_code: int
    function_error: str | None      # e.g. "Unhandled" when the function raised
    payload: Any                    # decoded JSON returned by the function (None for an async invoke)

    @property
    def succeeded(self) -> bool:
        return self.function_error is None and 200 <= self.status_code < 300


class LambdaClient:
    def __init__(self, region: str, boto_client: Any | None = None) -> None:
        self._client = boto_client or boto3.client("lambda", region_name=region)

    def invoke(self, function_name: str, payload: dict[str, Any]) -> InvocationResult:
        """Invoke synchronously (RequestResponse): wait for the function and return its decoded result."""
        response = self._call(function_name, payload, "RequestResponse")
        raw = response["Payload"].read()
        try:
            decoded = json.loads(raw) if raw else None
        except json.JSONDecodeError:
            decoded = raw.decode("utf-8", errors="replace")
        return self._result(function_name, response, decoded)

    def invoke_async(self, function_name: str, payload: dict[str, Any]) -> InvocationResult:
        """Invoke asynchronously (Event): AWS queues the call and answers 202 right away."""
        return self._result(function_name, self._call(function_name, payload, "Event"), None)

    def _call(self, function_name: str, payload: dict[str, Any], invocation_type: str) -> dict[str, Any]:
        try:
            return self._client.invoke(
                FunctionName=function_name,
                InvocationType=invocation_type,
                Payload=json.dumps(payload).encode("utf-8"),
            )
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code")
            if code == "ResourceNotFoundException":
                raise NotFoundError(f"Lambda function '{function_name}' not found") from exc
            if code == "AccessDeniedException":
                raise ExternalServiceError(
                    f"Not allowed to invoke Lambda '{function_name}': add it to invokable_lambda_names (Terraform)"
                ) from exc
            raise ExternalServiceError(f"Lambda invoke failed on {function_name}: {exc}") from exc
        except BotoCoreError as exc:
            raise ExternalServiceError(f"Lambda invoke failed on {function_name}: {exc}") from exc

    @staticmethod
    def _result(function_name: str, response: dict[str, Any], payload: Any) -> InvocationResult:
        return InvocationResult(
            function_name=function_name,
            request_id=response.get("ResponseMetadata", {}).get("RequestId", ""),
            status_code=response.get("StatusCode", 0),
            function_error=response.get("FunctionError"),
            payload=payload,
        )
