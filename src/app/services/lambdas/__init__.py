"""Lambda service: invoke an AWS Lambda by name from the API, synchronously or asynchronously.

It goes through the same gateway as the orchestrator (framework/gateways/aws/lambda_client.py).
Invocations are not recorded in the tracking table; use a pipeline with a `lambda` task for that.
The API's IAM role may only invoke the functions listed in Terraform's `invokable_lambda_names`.
"""
