"""Service: generate domain events (energy, mobility...). Publishing is done by EventPublisher."""

from __future__ import annotations

from typing import Any

from app.framework.exceptions import InvalidRequestError, NotFoundError
from app.services.events import GENERATORS, DomainEventsGenerator, EventData


class DomainEventsService:
    def __init__(self, generators: dict[str, type[DomainEventsGenerator]] | None = None) -> None:
        self._generators = generators or GENERATORS

    def catalog(self) -> list[dict[str, Any]]:
        """Domains, types, partition keys and JSON schemas, read from the models (shape of api DomainCatalog)."""
        return [
            {
                "domain": domain,
                "route": f"/events/{domain}",
                "max_count": generator.max_count,
                "types": [{"type": model.event_type, "partition_key": model.partition_key,
                           "json_schema": model.model_json_schema()}
                          for model in generator.event_models],
            }
            for domain, generator in self._generators.items()
        ]

    def domains(self) -> list[str]:
        return list(self._generators)

    def generate(self, domain: str, count: int, types: list[str] | None = None,
                 seed: int | None = None, inject_anomalies: bool = False) -> list[EventData]:
        """Every event of `count` entities of the domain, keeping only `types` (None = all).

        Every generation function runs whatever `types` is, so the kept events stay linked.
        """
        generator_class = self._generators.get(domain)
        if generator_class is None:
            raise NotFoundError(f"Unknown event domain {domain!r}. Available: {sorted(self._generators)}")

        available = generator_class.event_types()
        unknown = [t for t in types or [] if t not in available]
        if unknown:
            raise NotFoundError(f"Unknown {domain} event types {unknown}. Available: {available}")
        if count > generator_class.max_count:
            raise InvalidRequestError(
                f"count={count} is above the {domain} maximum ({generator_class.max_count}), "
                "which keeps a call under 5000 Kinesis records"
            )

        kept_types = set(types or available)
        generator = generator_class(seed=seed, inject_anomalies=inject_anomalies)
        return [e for e in generator.generate(count) if e.event_type in kept_types]