"""Mobility reference data: stations, routes, trains, passengers.

Deterministic (fixed REFERENCE_SEED, fixed sizes, cached): every call, restart or container sees the
same ids. The request seed never changes this data. Independent from the energy domain: its own city
list, its own id prefixes (STA-, RTE-, TRN-, PAX-).
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from functools import lru_cache

from app.services.events.mobility.models import AgeBand, LoyaltyTier, TrainType

REFERENCE_SEED = 20261216
ROUTE_COUNT = 25
TRAIN_COUNT = 40
PASSENGER_COUNT = 3000
TRACK_FACTOR = 1.2                  # tracks are longer than the straight line
SCHEDULED_SPEED_KMH = 150           # average speed used for the timetable, stops included

# (city, region, latitude, longitude): French place names
CITIES: tuple[tuple[str, str, float, float], ...] = (
    ("Paris", "Île-de-France", 48.8566, 2.3522),
    ("Lyon", "Auvergne-Rhône-Alpes", 45.7640, 4.8357),
    ("Grenoble", "Auvergne-Rhône-Alpes", 45.1885, 5.7245),
    ("Clermont-Ferrand", "Auvergne-Rhône-Alpes", 45.7772, 3.0870),
    ("Marseille", "Provence-Alpes-Côte d'Azur", 43.2965, 5.3698),
    ("Nice", "Provence-Alpes-Côte d'Azur", 43.7102, 7.2620),
    ("Avignon", "Provence-Alpes-Côte d'Azur", 43.9493, 4.8055),
    ("Aix-en-Provence", "Provence-Alpes-Côte d'Azur", 43.5297, 5.4474),
    ("Toulon", "Provence-Alpes-Côte d'Azur", 43.1242, 5.9280),
    ("Lille", "Hauts-de-France", 50.6292, 3.0573),
    ("Bordeaux", "Nouvelle-Aquitaine", 44.8378, -0.5792),
    ("Toulouse", "Occitanie", 43.6047, 1.4442),
    ("Montpellier", "Occitanie", 43.6108, 3.8767),
    ("Nantes", "Pays de la Loire", 47.2184, -1.5536),
    ("Angers", "Pays de la Loire", 47.4784, -0.5632),
    ("Le Mans", "Pays de la Loire", 48.0061, 0.1996),
    ("Rennes", "Bretagne", 48.1173, -1.6778),
    ("Strasbourg", "Grand Est", 48.5734, 7.7521),
    ("Reims", "Grand Est", 49.2583, 4.0317),
    ("Metz", "Grand Est", 49.1193, 6.1757),
    ("Nancy", "Grand Est", 48.6921, 6.1844),
    ("Dijon", "Bourgogne-Franche-Comté", 47.3220, 5.0415),
    ("Tours", "Centre-Val de Loire", 47.3941, 0.6848),
)

# (station name, city): every city above has at least one station
STATIONS: tuple[tuple[str, str], ...] = (
    ("Paris Gare de Lyon", "Paris"), ("Paris Montparnasse", "Paris"), ("Paris Nord", "Paris"),
    ("Paris Est", "Paris"), ("Lyon Part-Dieu", "Lyon"), ("Lyon Perrache", "Lyon"),
    ("Marseille Saint-Charles", "Marseille"), ("Lille Flandres", "Lille"), ("Lille Europe", "Lille"),
    ("Bordeaux Saint-Jean", "Bordeaux"), ("Toulouse Matabiau", "Toulouse"), ("Nantes", "Nantes"),
    ("Rennes", "Rennes"), ("Strasbourg", "Strasbourg"), ("Nice Ville", "Nice"),
    ("Montpellier Saint-Roch", "Montpellier"), ("Montpellier Sud de France", "Montpellier"),
    ("Grenoble", "Grenoble"), ("Dijon Ville", "Dijon"), ("Tours", "Tours"),
    ("Saint-Pierre-des-Corps", "Tours"), ("Le Mans", "Le Mans"), ("Angers Saint-Laud", "Angers"),
    ("Reims", "Reims"), ("Metz Ville", "Metz"), ("Nancy Ville", "Nancy"), ("Avignon TGV", "Avignon"),
    ("Aix-en-Provence TGV", "Aix-en-Provence"), ("Toulon", "Toulon"), ("Clermont-Ferrand", "Clermont-Ferrand"),
)

# Fictional train operators
OPERATOR_NAMES: tuple[str, ...] = ("Alpha Rail", "Blue Line Rail", "Coastal Trains")
SEAT_CAPACITY = {TrainType.HIGH_SPEED: (350, 600), TrainType.INTERCITY: (200, 400), TrainType.REGIONAL: (100, 250)}


@dataclass(frozen=True, slots=True)
class Station:
    station_id: str
    station_name: str
    city: str
    region: str
    latitude: float
    longitude: float
    platform_count: int


@dataclass(frozen=True, slots=True)
class Route:
    route_id: str
    origin_station_id: str
    destination_station_id: str
    distance_km: float
    scheduled_duration_min: int


@dataclass(frozen=True, slots=True)
class Train:
    train_id: str
    train_number: str
    train_type: TrainType
    seat_capacity: int
    operator_name: str


@dataclass(frozen=True, slots=True)
class Passenger:
    passenger_id: str
    loyalty_tier: LoyaltyTier
    age_band: AgeBand
    home_city: str
    created_at: datetime


@dataclass(frozen=True)
class MobilityReferenceData:
    stations: dict[str, Station]
    routes: dict[str, Route]
    trains: dict[str, Train]
    passengers: dict[str, Passenger]


def distance_km(a: Station, b: Station) -> float:
    """Great-circle distance (haversine)."""
    lat1, lat2 = math.radians(a.latitude), math.radians(b.latitude)
    d_lat, d_lon = lat2 - lat1, math.radians(b.longitude - a.longitude)
    h = math.sin(d_lat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(d_lon / 2) ** 2
    return 6371.0 * 2 * math.asin(math.sqrt(h))


def build_reference_data(seed: int = REFERENCE_SEED) -> MobilityReferenceData:
    """Build every entity from one seeded rng (same seed -> same entities, ids included)."""
    rng = random.Random(seed)
    city_info = {name: (region, lat, lon) for name, region, lat, lon in CITIES}

    stations = {}
    for n, (name, city) in enumerate(STATIONS, start=1):
        region, lat, lon = city_info[city]
        station = Station(
            station_id=f"STA-{n:04d}",
            station_name=name,
            city=city,
            region=region,
            latitude=round(lat + rng.uniform(-0.02, 0.02), 6),
            longitude=round(lon + rng.uniform(-0.02, 0.02), 6),
            platform_count=rng.randint(6, 26) if city == "Paris" else rng.randint(2, 14),
        )
        stations[station.station_id] = station

    # Distinct (origin, destination) pairs between two different cities
    routes: dict[str, Route] = {}
    pairs: set[tuple[str, str]] = set()
    station_list = list(stations.values())
    while len(routes) < ROUTE_COUNT:
        origin, destination = rng.sample(station_list, 2)
        if origin.city == destination.city or (origin.station_id, destination.station_id) in pairs:
            continue
        pairs.add((origin.station_id, destination.station_id))
        km = round(distance_km(origin, destination) * TRACK_FACTOR, 1)
        route = Route(
            route_id=f"RTE-{len(routes) + 1:04d}",
            origin_station_id=origin.station_id,
            destination_station_id=destination.station_id,
            distance_km=km,
            scheduled_duration_min=round(km / SCHEDULED_SPEED_KMH * 60) + 15,
        )
        routes[route.route_id] = route

    trains = {}
    train_numbers = rng.sample(range(1000, 10000), TRAIN_COUNT)
    for n in range(1, TRAIN_COUNT + 1):
        train_type = rng.choices(list(TrainType), weights=(40, 25, 35))[0]
        train = Train(
            train_id=f"TRN-{n:04d}",
            train_number=str(train_numbers[n - 1]),
            train_type=train_type,
            seat_capacity=rng.randint(*SEAT_CAPACITY[train_type]),
            operator_name=rng.choice(OPERATOR_NAMES),
        )
        trains[train.train_id] = train

    utc = timezone.utc
    start = datetime(2015, 1, 1, tzinfo=utc)
    span_s = int((datetime(2025, 12, 31, tzinfo=utc) - start).total_seconds())
    passengers = {}
    for n in range(1, PASSENGER_COUNT + 1):
        passenger = Passenger(
            passenger_id=f"PAX-{n:06d}",
            loyalty_tier=rng.choices(list(LoyaltyTier), weights=(55, 25, 15, 5))[0],
            age_band=rng.choices(list(AgeBand), weights=(20, 60, 20))[0],
            home_city=rng.choice(CITIES)[0],
            created_at=start + timedelta(seconds=rng.randint(0, span_s)),
        )
        passengers[passenger.passenger_id] = passenger

    return MobilityReferenceData(stations=stations, routes=routes, trains=trains, passengers=passengers)


@lru_cache(maxsize=1)
def get_reference_data() -> MobilityReferenceData:
    """The reference data of this process (built once, identical in every process)."""
    return build_reference_data()
