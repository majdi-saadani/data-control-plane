"""Energy reference data: customers, locations, meters, contracts.

Deterministic (fixed REFERENCE_SEED, fixed sizes, cached): every call, restart or container sees the
same ids, so dimension events of different calls describe the same entities. The request seed never
changes this data. Independent from the mobility domain: its own city list, its own id prefixes.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache

from app.services.events.energy.models import ContractOffer, ContractStatus, CustomerSegment, HousingType, MeterType

REFERENCE_SEED = 20261215
CUSTOMER_COUNT = 500
SECOND_LOCATION_COUNT = 100        # customers with a second location: 600 locations in total
TERMINATED_RATIO = 0.08

# (city, postal code, region): French place names
CITIES: tuple[tuple[str, str, str], ...] = (
    ("Paris", "75011", "Île-de-France"),
    ("Boulogne-Billancourt", "92100", "Île-de-France"),
    ("Versailles", "78000", "Île-de-France"),
    ("Lyon", "69003", "Auvergne-Rhône-Alpes"),
    ("Grenoble", "38000", "Auvergne-Rhône-Alpes"),
    ("Marseille", "13008", "Provence-Alpes-Côte d'Azur"),
    ("Nice", "06000", "Provence-Alpes-Côte d'Azur"),
    ("Lille", "59000", "Hauts-de-France"),
    ("Amiens", "80000", "Hauts-de-France"),
    ("Bordeaux", "33000", "Nouvelle-Aquitaine"),
    ("Toulouse", "31000", "Occitanie"),
    ("Montpellier", "34000", "Occitanie"),
    ("Nantes", "44000", "Pays de la Loire"),
    ("Rennes", "35000", "Bretagne"),
    ("Strasbourg", "67000", "Grand Est"),
    ("Dijon", "21000", "Bourgogne-Franche-Comté"),
    ("Tours", "37000", "Centre-Val de Loire"),
)

# Fictional street names for the fictional addresses
STREET_NAMES: tuple[str, ...] = (
    "Rue des Lilas", "Avenue des Tilleuls", "Rue du Moulin", "Boulevard des Peupliers",
    "Impasse des Cerisiers", "Rue de la Fontaine", "Allée des Érables", "Chemin des Vignes",
)

# Surface range (m2) by housing type
SURFACE_M2 = {
    HousingType.APARTMENT: (25, 110),
    HousingType.HOUSE: (70, 220),
    HousingType.OFFICE: (80, 600),
    HousingType.SHOP: (40, 300),
}


# Grid sensors of the real-time path (energy.measurement): not linked to customers or contracts
SITE_BY_SENSOR: dict[str, str] = {
    "SENS-FR-IDF-0001": "SITE-PARIS-EST",
    "SENS-FR-IDF-0002": "SITE-PARIS-EST",
    "SENS-FR-IDF-0003": "SITE-CRETEIL",
    "SENS-FR-HDF-0010": "SITE-LILLE",
    "SENS-FR-PAC-0021": "SITE-MARSEILLE",
}


@dataclass(frozen=True, slots=True)
class Customer:
    customer_id: str
    segment: CustomerSegment
    region: str
    city: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class Location:
    location_id: str
    customer_id: str
    address_line: str
    postal_code: str
    city: str
    region: str
    housing_type: HousingType
    surface_m2: int


@dataclass(frozen=True, slots=True)
class Meter:
    meter_id: str
    location_id: str
    meter_type: MeterType
    installed_at: datetime


@dataclass(frozen=True, slots=True)
class Contract:
    contract_id: str
    customer_id: str
    meter_id: str
    location_id: str
    offer: ContractOffer
    subscribed_power_kva: int
    start_date: date
    end_date: date | None
    status: ContractStatus


@dataclass(frozen=True)
class EnergyReferenceData:
    customers: dict[str, Customer]
    locations: dict[str, Location]
    meters: dict[str, Meter]
    contracts: dict[str, Contract]      # one per meter, same number: LOC-n <-> MTR-n <-> CTR-n


def _random_datetime(rng: random.Random, start: datetime, end: datetime) -> datetime:
    return start + timedelta(seconds=rng.randint(0, int((end - start).total_seconds())))


def build_reference_data(seed: int = REFERENCE_SEED) -> EnergyReferenceData:
    """Build every entity from one seeded rng (same seed -> same entities, ids included)."""
    rng = random.Random(seed)
    utc = timezone.utc

    customers = {}
    for n in range(1, CUSTOMER_COUNT + 1):
        city, _, region = rng.choice(CITIES)
        customer = Customer(
            customer_id=f"CUST-{n:06d}",
            segment=CustomerSegment.BUSINESS if rng.random() < 0.15 else CustomerSegment.RESIDENTIAL,
            region=region,
            city=city,
            created_at=_random_datetime(rng, datetime(2012, 1, 1, tzinfo=utc), datetime(2024, 12, 31, tzinfo=utc)),
        )
        customers[customer.customer_id] = customer

    # One location in the customer's city, plus a second one (any city) for some customers
    owners = [(c, (c.city, next(p for name, p, _ in CITIES if name == c.city), c.region)) for c in customers.values()]
    owners += [(c, rng.choice(CITIES)) for c in rng.sample(list(customers.values()), SECOND_LOCATION_COUNT)]

    locations, meters, contracts = {}, {}, {}
    for n, (customer, (city, postal_code, region)) in enumerate(owners, start=1):
        if customer.segment == CustomerSegment.BUSINESS:
            housing_type = rng.choice((HousingType.OFFICE, HousingType.SHOP))
        else:
            housing_type = HousingType.APARTMENT if rng.random() < 0.55 else HousingType.HOUSE
        location = Location(
            location_id=f"LOC-{n:06d}",
            customer_id=customer.customer_id,
            address_line=f"{rng.randint(1, 120)} {rng.choice(STREET_NAMES)}",
            postal_code=postal_code,
            city=city,
            region=region,
            housing_type=housing_type,
            surface_m2=rng.randint(*SURFACE_M2[housing_type]),
        )
        meter = Meter(
            meter_id=f"MTR-{n:06d}",
            location_id=location.location_id,
            meter_type=MeterType.SMART if rng.random() < 0.85 else MeterType.LEGACY,
            installed_at=_random_datetime(rng, datetime(2012, 1, 1, tzinfo=utc), datetime(2022, 12, 31, tzinfo=utc)),
        )

        if customer.segment == CustomerSegment.BUSINESS:
            power = rng.choice((12, 36))
        else:
            power = rng.choices((3, 6, 9, 12), weights=(10, 45, 35, 10))[0]
        start_date = meter.installed_at.date() + timedelta(days=rng.randint(1, 400))
        terminated = rng.random() < TERMINATED_RATIO
        contract = Contract(
            contract_id=f"CTR-{n:06d}",
            customer_id=customer.customer_id,
            meter_id=meter.meter_id,
            location_id=location.location_id,
            offer=rng.choices(list(ContractOffer), weights=(45, 40, 15))[0],
            subscribed_power_kva=power,
            start_date=start_date,
            # Terminated contracts ended between 2025-01-01 and 2025-12-31: before any generated fact
            end_date=date(2025, 1, 1) + timedelta(days=rng.randint(0, 364)) if terminated else None,
            status=ContractStatus.TERMINATED if terminated else ContractStatus.ACTIVE,
        )
        locations[location.location_id] = location
        meters[meter.meter_id] = meter
        contracts[contract.contract_id] = contract

    return EnergyReferenceData(customers=customers, locations=locations, meters=meters, contracts=contracts)


@lru_cache(maxsize=1)
def get_reference_data() -> EnergyReferenceData:
    """The reference data of this process (built once, identical in every process)."""
    return build_reference_data()
