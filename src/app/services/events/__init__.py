"""Domain event generators, published by POST /events/<domain>.

The domains are independent (no shared ids or data, no import between energy/ and mobility/); this
module is the only one that imports both. Catalogue: .claude/skills/event-generator/references/catalogue.md
"""

from app.services.events.base import DomainEventsGenerator, EventData
from app.services.events.energy import EnergyEventsGenerator
from app.services.events.mobility import MobilityEventsGenerator

GENERATORS: dict[str, type[DomainEventsGenerator]] = {
    EnergyEventsGenerator.domain: EnergyEventsGenerator,
    MobilityEventsGenerator.domain: MobilityEventsGenerator,
}

__all__ = ["GENERATORS", "DomainEventsGenerator", "EnergyEventsGenerator", "EventData", "MobilityEventsGenerator"]
