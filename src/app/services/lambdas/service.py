"""Invoke a Lambda by name. The request's call_id is added to the payload, as pipelines do."""

from __future__ import annotations

import logging
from typing import Any

from app.framework.gateways.aws.lambda_client import InvocationResult, LambdaClient

logger = logging.getLogger(__name__)


class LambdaService:
    def __init__(self, client: LambdaClient) -> None:
        self._client = client

    def invoke(self, function_name: str, payload: dict[str, Any], call_id: str, wait: bool = True) -> InvocationResult:
        """wait=True: run the function and return its result. wait=False: queue it and return at once."""
        body = {**payload, "call_id": call_id}
        result = self._client.invoke(function_name, body) if wait else self._client.invoke_async(function_name, body)
        logger.info("Lambda %s invoked (wait=%s): request %s, error=%s",
                    function_name, wait, result.request_id, result.function_error)
        return result
