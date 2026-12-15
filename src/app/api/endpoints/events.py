"""/events endpoints: send sensor events and domain events (energy, mobility) to Kinesis."""

from fastapi import APIRouter, Request

from app.api.dependencies import DomainEventSenderDep, EventSenderDep
from app.schemas.events import (
    DomainCatalog,
    GenerateDomainEventsRequest,
    GenerateDomainEventsResponse,
    SendEventsRequest,
    SendEventsResponse,
)

router = APIRouter(prefix="/events", tags=["events"])


@router.post("/send", response_model=SendEventsResponse)
def send_events(body: SendEventsRequest, request: Request, service: EventSenderDep) -> SendEventsResponse:
    """Generate `count` events (~15% duplicates, ~15% negative readings) and publish them to Kinesis.

    Every record is wrapped in the envelope {call_id, type, emitted_at, data};
    call_id is this request's X-Request-ID.
    """
    return service.send(body, call_id=request.state.request_id)


@router.get("/catalog", response_model=list[DomainCatalog])
def events_catalog(service: DomainEventSenderDep) -> list[DomainCatalog]:
    """Domains, event types, their partition key and the JSON schema of their `data`."""
    return service.catalog()


@router.post("/energy", response_model=GenerateDomainEventsResponse)
def send_energy_events(body: GenerateDomainEventsRequest, request: Request,
                       service: DomainEventSenderDep) -> GenerateDomainEventsResponse:
    """Generate and publish the linked energy events of `count` contracts (~14 records per contract).

    Dimension ids (CUST-, LOC-, MTR-, CTR-) are the same in every call. No anomalies are injected.
    """
    return service.send("energy", body, call_id=request.state.request_id)


@router.post("/mobility", response_model=GenerateDomainEventsResponse)
def send_mobility_events(body: GenerateDomainEventsRequest, request: Request,
                         service: DomainEventSenderDep) -> GenerateDomainEventsResponse:
    """Generate and publish the linked mobility events of `count` trips (~60 records per trip).

    Dimension ids (STA-, RTE-, TRN-, PAX-) are the same in every call. No anomalies are injected.
    """
    return service.send("mobility", body, call_id=request.state.request_id)
