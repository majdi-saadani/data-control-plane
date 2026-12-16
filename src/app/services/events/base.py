"""Shared base of the domain event generators: payload model and generator class.

No business data here: each domain (energy/, mobility/) owns its models, reference data and generator.
The only thing the domains share is the envelope (envelope.py), so their events can go to the
same Kinesis stream.
"""

from __future__ import annotations

import random
import uuid
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from typing import Annotated, Any, ClassVar

from pydantic import BaseModel, ConfigDict, PlainSerializer


def to_iso_utc(moment: datetime) -> str:
    """ISO 8601 UTC with milliseconds and a trailing Z: "2026-12-15T09:58:12.000Z"."""
    return moment.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


UtcDatetime = Annotated[datetime, PlainSerializer(to_iso_utc, return_type=str)]


class EventData(BaseModel):
    """Base of every event payload (the envelope's `data`)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    event_type: ClassVar[str]       # e.g. "energy.contract.user"
    partition_key: ClassVar[str]    # name of the field used as Kinesis partition key

    event_id: str
    timestamp: UtcDatetime

    def to_dict(self) -> dict[str, Any]:
        """The envelope's `data` (envelope.py::PublishableEvent)."""
        return self.model_dump(mode="json")


class DomainEventsGenerator(ABC):
    """One subclass per domain; `generate(count)` returns every event of the call, dimensions first."""

    domain: ClassVar[str]
    event_models: ClassVar[tuple[type[EventData], ...]]   # the domain's EVENT_MODELS
    max_count: ClassVar[int]                              # keeps a call under 5000 records

    def __init__(self, seed: int | None = None, *, now: datetime | None = None,
                 inject_anomalies: bool = False) -> None:
        self.rng = random.Random(seed)
        # Opt-in data quality issues (duplicates, invalid values...): each domain decides what it injects
        self.inject_anomalies = inject_anomalies
        # One clock per call (injectable in tests): every event of the call is placed relative to it
        self._now = (now or datetime.now(timezone.utc)).replace(microsecond=0)

    @abstractmethod
    def generate(self, count: int) -> list[EventData]:
        """Every event of the call: dimensions first, then facts."""

    # ------------------------------------------------------------------ catalogue

    @classmethod
    def event_types(cls) -> list[str]:
        return [model.event_type for model in cls.event_models]

    # ------------------------------------------------------------------ helpers

    def now(self) -> datetime:
        return self._now

    def new_event_id(self) -> str:
        """UUID4 drawn from the seeded rng: same seed -> same event ids."""
        return str(uuid.UUID(int=self.rng.getrandbits(128), version=4))

    def new_fact_id(self, prefix: str) -> str:
        """Fact id drawn from the seeded rng: "PAY-3fa9c1d2e4b7"."""
        return f"{prefix}-{self.rng.getrandbits(48):012x}"

    @staticmethod
    def stable_rng(*parts: str) -> random.Random:
        """Rng seeded by business keys: identical in every call and process (str seeds are hashed with SHA-512).

        For values that must not change from one call to another (e.g. the reading of a meter on a day).
        """
        return random.Random("|".join(parts))
