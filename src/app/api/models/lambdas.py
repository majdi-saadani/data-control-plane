"""Request/response models of the /lambdas endpoints."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from app.framework.gateways.aws.lambda_client import InvocationResult


class InvokeLambdaRequest(BaseModel):
    payload: dict[str, Any] = Field(default_factory=dict, description="Event sent to the function (call_id is added)")
    wait: bool = Field(default=True, description="true: wait for the result; false: asynchronous, returns at once")


class InvokeLambdaResponse(BaseModel):
    function_name: str
    call_id: str
    request_id: str = Field(description="AWS request id: find the logs in CloudWatch with it")
    status: str = Field(description="SUCCESS, FAILED (the function raised) or ACCEPTED (asynchronous)")
    function_error: str | None = None
    payload: Any = Field(default=None, description="What the function returned (synchronous only)")

    @classmethod
    def from_result(cls, result: InvocationResult, call_id: str, wait: bool) -> InvokeLambdaResponse:
        status = "ACCEPTED" if not wait else ("SUCCESS" if result.succeeded else "FAILED")
        return cls(function_name=result.function_name, call_id=call_id, request_id=result.request_id,
                   status=status, function_error=result.function_error, payload=result.payload)
