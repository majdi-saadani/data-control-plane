"""FastAPI dependency injection: builds services from Settings.

Tests replace these functions via `app.dependency_overrides`.
Long-lived objects (pipeline registry, tracking repository) are cached per process.
"""

from functools import lru_cache
from typing import Annotated

from fastapi import Depends

from app.framework.config import Settings, get_settings
from app.framework.exceptions import ServiceNotConfiguredError
from app.framework.gateways.aws.dynamodb_tracking_repository import DynamoDBTrackingRepository
from app.framework.gateways.aws.kinesis_client import KinesisClient
from app.framework.gateways.aws.lambda_client import LambdaClient
from app.framework.gateways.databricks.jobs_client import DatabricksClient
from app.services.databricks.service import DatabricksJobsService
from app.services.events.publisher import EventPublisher
from app.services.events.service import DomainEventsService
from app.services.lambdas.service import LambdaService
from app.services.orchestration.executors import (
    DatabricksJobExecutor,
    EventsExecutor,
    LambdaExecutor,
    TaskExecutor,
)
from app.services.orchestration.orchestrator import PipelineOrchestrator
from app.services.orchestration.registry import PipelineRegistry
from app.services.orchestration.tracking import InMemoryTrackingRepository, TrackingRepository

SettingsDep = Annotated[Settings, Depends(get_settings)]


def get_event_publisher(settings: SettingsDep) -> EventPublisher:
    """Generic publisher: sends whatever events it is given to the Kinesis stream."""
    return EventPublisher(KinesisClient(stream_name=settings.kinesis_stream_name, region=settings.aws_region))


def get_domain_events() -> DomainEventsService:
    """Domain event generation (energy, mobility...): no AWS needed."""
    return DomainEventsService()


def _databricks_client(settings: Settings) -> DatabricksClient:
    if not settings.databricks_configured:
        raise ServiceNotConfiguredError("Databricks is not configured (DATABRICKS_HOST / DATABRICKS_TOKEN)")
    return DatabricksClient(
        host=settings.databricks_host,
        token=settings.databricks_token,
        timeout_s=settings.databricks_timeout_s,
    )


def get_lambda_service(settings: SettingsDep) -> LambdaService:
    return LambdaService(LambdaClient(region=settings.aws_region))


def get_databricks_service(settings: SettingsDep) -> DatabricksJobsService:
    return DatabricksJobsService(_databricks_client(settings))


@lru_cache
def _registry(folder: str) -> PipelineRegistry:
    return PipelineRegistry.from_directory(folder)


def get_pipeline_registry(settings: SettingsDep) -> PipelineRegistry:
    return _registry(settings.pipelines_dir)


@lru_cache
def _repository(backend: str, table_name: str, region: str) -> TrackingRepository:
    if backend == "memory":
        return InMemoryTrackingRepository()
    return DynamoDBTrackingRepository(table_name=table_name, region=region)


def get_tracking_repository(settings: SettingsDep) -> TrackingRepository:
    return _repository(settings.tracking_backend, settings.tracking_table_name, settings.aws_region)


def get_orchestrator(settings: SettingsDep) -> PipelineOrchestrator:
    executors: dict[str, TaskExecutor] = {
        "events": EventsExecutor(get_domain_events(), get_event_publisher(settings)),
        "lambda": LambdaExecutor(LambdaClient(region=settings.aws_region)),
    }
    if settings.databricks_configured:
        # Without Databricks credentials, pipelines containing databricks_job tasks return 503 at start
        executors["databricks_job"] = DatabricksJobExecutor(_databricks_client(settings), settings.poll_interval_s)
    return PipelineOrchestrator(
        registry=get_pipeline_registry(settings),
        repository=get_tracking_repository(settings),
        executors=executors,
        default_task_timeout_min=settings.default_task_timeout_min,
    )


EventPublisherDep = Annotated[EventPublisher, Depends(get_event_publisher)]
DomainEventsDep = Annotated[DomainEventsService, Depends(get_domain_events)]
DatabricksDep = Annotated[DatabricksJobsService, Depends(get_databricks_service)]
LambdaDep = Annotated[LambdaService, Depends(get_lambda_service)]
PipelineRegistryDep = Annotated[PipelineRegistry, Depends(get_pipeline_registry)]
OrchestratorDep = Annotated[PipelineOrchestrator, Depends(get_orchestrator)]
