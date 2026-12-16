"""Request/response models of the /events endpoints (one POST /events/<domain> route per registered domain)."""

from typing import Any

from pydantic import BaseModel, Field


class GenerateDomainEventsRequest(BaseModel):
    count: int = Field(
        default=10, ge=1,
        description="Scale of the call (energy: contracts and sensor measurements, mobility: trips); "
                    "max_count per domain in GET /events/catalog",
    )
    types: list[str] | None = Field(
        default=None,
        description="Types to publish, e.g. [\"energy.measurement\"]; null = every type. "
                    "Every type is still generated so the ids stay linked.",
    )
    seed: int | None = Field(default=None, description="Random seed of the facts and values (dimension ids never change)")
    inject_anomalies: bool = Field(
        default=False,
        description="Inject data quality issues defined by the domain "
                    "(energy: ~15% duplicate and ~15% negative sensor measurements)",
    )
    dry_run: bool = Field(default=False, description="Generate without publishing to Kinesis")


class GenerateDomainEventsResponse(BaseModel):
    stream_name: str
    call_id: str = Field(description="Envelope call_id of every published record (= X-Request-ID)")
    domain: str
    generated_by_type: dict[str, int]
    generated: int
    sent: int
    failed: int
    dry_run: bool


class EventTypeInfo(BaseModel):
    type: str
    partition_key: str = Field(description="data field used as the Kinesis partition key")
    json_schema: dict[str, Any] = Field(description="JSON schema of the envelope's `data`")


class DomainCatalog(BaseModel):
    domain: str
    route: str
    max_count: int
    types: list[EventTypeInfo]
