"""Energy domain: customers, supply points, meters, contracts, consumption, billing, churn, outages."""

from app.domain.events.energy.generator import EnergyEventsGenerator

__all__ = ["EnergyEventsGenerator"]
