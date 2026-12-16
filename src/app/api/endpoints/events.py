"""/events endpoints: one `POST /events/<domain>` route per registered domain, plus the catalogue.

The domain routes are created from GENERATORS (services/events/__init__.py): adding or removing a
domain is adding or removing its folder and its line there, nothing to change here.
"""

from collections.abc import Callable
from inspect import cleandoc

from fastapi import APIRouter, Request

from app.api.dependencies import DomainEventsDep, EventPublisherDep
from app.api.models.events import DomainCatalog, GenerateDomainEventsRequest, GenerateDomainEventsResponse
from app.services.events import GENERATORS

router = APIRouter(prefix="/events", tags=["events"])


@router.get("/catalog", response_model=list[DomainCatalog])
def events_catalog(domain_events: DomainEventsDep) -> list[DomainCatalog]:
    """Domains, event types, their partition key and the JSON schema of their `data`."""
    return domain_events.catalog()


def _domain_endpoint(domain: str) -> Callable[..., GenerateDomainEventsResponse]:
    """Route handler for one domain: generate its events, then hand them to the generic publisher."""

    def generate_and_publish(body: GenerateDomainEventsRequest, request: Request, domain_events: DomainEventsDep,
                             publisher: EventPublisherDep) -> GenerateDomainEventsResponse:
        events = domain_events.generate(domain, count=body.count, types=body.types, seed=body.seed,
                                        inject_anomalies=body.inject_anomalies)
        report = publisher.publish(events, call_id=request.state.request_id, dry_run=body.dry_run)
        return GenerateDomainEventsResponse(
            stream_name=report.stream_name,
            call_id=report.call_id,
            domain=domain,
            generated_by_type=report.published_by_type,
            generated=report.published,
            sent=report.sent,
            failed=report.failed,
            dry_run=report.dry_run,
        )

    return generate_and_publish


for _domain, _generator in GENERATORS.items():
    router.add_api_route(
        f"/{_domain}",
        _domain_endpoint(_domain),
        methods=["POST"],
        response_model=GenerateDomainEventsResponse,
        name=f"generate_{_domain}_events",
        summary=f"Generate and publish {_domain} events",
        description=cleandoc(_generator.__doc__ or ""),
    )
