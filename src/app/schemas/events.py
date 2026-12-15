"""Request/response schemas for the /events endpoints."""

from typing import Any

from pydantic import BaseModel, Field


class SendEventsRequest(BaseModel):
    count: int = Field(default=20, ge=1, le=5000, description="Number of events to generate")
    seed: int | None = Field(default=None, description="Random seed (reproducibility)")
    dry_run: bool = Field(default=False, description="Generate without publishing to Kinesis")


class SendEventsResponse(BaseModel):
    stream_name: str
    call_id: str = Field(description="Envelope call_id of every published record (= X-Request-ID)")
    generated: int
    duplicates: int
    negatives: int
    sent: int
    failed: int
    dry_run: bool


# ---------------------------------------------------------------- domain events (/events/<domain>)

class GenerateDomainEventsRequest(BaseModel):
    count: int = Field(
        default=10, ge=1,
        description="Scale of the call: contracts for energy (max 350), trips for mobility (max 35)",
    )
    types: list[str] | None = Field(
        default=None,
        description="Types to publish, e.g. [\"energy.contract.user\"]; null = every type. "
                    "Every type is still generated so the ids stay linked.",
    )
    seed: int | None = Field(default=None, description="Random seed of the facts and values (dimension ids never change)")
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
