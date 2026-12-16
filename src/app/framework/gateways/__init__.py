"""Gateways: the implementation of every external component, grouped by provider.

    aws/          Kinesis, Lambda (boto3), DynamoDB tracking repository
    databricks/   Jobs API 2.1 (httpx)

Only this package talks to the outside world (it lives in framework/ because
services use it too, not only the API). Services depend on these classes (or on the
TrackingRepository protocol), never on boto3 or httpx directly; tests replace them with fakes.
"""
