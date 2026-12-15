"""Service: generate domain events (energy, mobility...), filter types, wrap them in the envelope, publish to Kinesis."""

from __future__ import annotations

from collections import Counter

from app.clients.kinesis_client import KinesisClient
from app.core.exceptions import InvalidRequestError, NotFoundError
from app.domain.envelope import wrap
from app.domain.events import GENERATORS, DomainEventsGenerator
from app.schemas.events import (
    DomainCatalog,
    EventTypeInfo,
    GenerateDomainEventsRequest,
    GenerateDomainEventsResponse,
)


class DomainEventSenderService:
    def __init__(self, kinesis: KinesisClient,
                 generators: dict[str, type[DomainEventsGenerator]] | None = None) -> None:
        self._kinesis = kinesis
        self._generators = generators or GENERATORS

    def catalog(self) -> list[DomainCatalog]:
        """Domains, types, partition keys and JSON schemas, read from the models."""
        return [
            DomainCatalog(
                domain=domain,
                route=f"/events/{domain}",
                max_count=generator.max_count,
                types=[EventTypeInfo(type=model.event_type, partition_key=model.partition_key,
                                     json_schema=model.model_json_schema())
                       for model in generator.event_models],
            )
            for domain, generator in self._generators.items()
        ]

    def send(self, domain: str, request: GenerateDomainEventsRequest, call_id: str) -> GenerateDomainEventsResponse:
        generator_class = self._generators.get(domain)
        if generator_class is None:
            raise NotFoundError(f"Unknown event domain {domain!r}. Available: {sorted(self._generators)}")

        available = generator_class.event_types()
        unknown = [t for t in request.types or [] if t not in available]
        if unknown:
            raise NotFoundError(f"Unknown {domain} event types {unknown}. Available: {available}")
        if request.count > generator_class.max_count:
            raise InvalidRequestError(
                f"count={request.count} is above the {domain} maximum ({generator_class.max_count}), "
                "which keeps a call under 5000 Kinesis records"
            )

        generator = generator_class(seed=request.seed)
        # Every function runs (ids stay linked); only the requested types are published
        published_types = set(request.types or available)
        events = [e for e in generator.generate(request.count) if e.event_type in published_types]
        records = [wrap(e.model_dump(mode="json"), call_id=call_id, event_type=e.event_type) for e in events]

        sent = failed = 0
        if not request.dry_run:
            # The default partition key (data.sensor_id) does not exist in domain events
            result = self._kinesis.publish(records, partition_key=generator_class.partition_key)
            sent, failed = result.sent, result.failed

        return GenerateDomainEventsResponse(
            stream_name=self._kinesis.stream_name,
            call_id=call_id,
            domain=domain,
            generated_by_type=dict(Counter(e.event_type for e in events)),
            generated=len(events),
            sent=sent,
            failed=failed,
            dry_run=request.dry_run,
        )
