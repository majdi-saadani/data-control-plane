"""/lambdas endpoints: invoke an AWS Lambda by name (not recorded as a pipeline run)."""

from fastapi import APIRouter, Request, Response, status

from app.api.dependencies import LambdaDep
from app.api.models.lambdas import InvokeLambdaRequest, InvokeLambdaResponse

router = APIRouter(prefix="/lambdas", tags=["lambdas"])


@router.post("/{function_name}/invoke", response_model=InvokeLambdaResponse)
def invoke_lambda(function_name: str, request: Request, response: Response, service: LambdaDep,
                  body: InvokeLambdaRequest | None = None) -> InvokeLambdaResponse:
    """Invoke a Lambda by name. 200 with its result (status SUCCESS or FAILED), or 202 when `wait` is false.

    404 if the function does not exist, 502 if the API is not allowed to invoke it.
    """
    body = body or InvokeLambdaRequest()
    call_id = request.state.request_id
    result = service.invoke(function_name, body.payload, call_id=call_id, wait=body.wait)
    if not body.wait:
        response.status_code = status.HTTP_202_ACCEPTED
    return InvokeLambdaResponse.from_result(result, call_id=call_id, wait=body.wait)
