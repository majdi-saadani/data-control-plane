"""Mobility event payloads: one Pydantic model per event type (see the event-generator catalogue)."""

from __future__ import annotations

from datetime import date
from enum import StrEnum
from typing import ClassVar

from pydantic import Field

from app.services.events.base import EventData, UtcDatetime

# ---------------------------------------------------------------- enums


class TrainType(StrEnum):
    HIGH_SPEED = "HIGH_SPEED"
    INTERCITY = "INTERCITY"
    REGIONAL = "REGIONAL"


class LoyaltyTier(StrEnum):
    NONE = "NONE"
    SILVER = "SILVER"
    GOLD = "GOLD"
    PLATINUM = "PLATINUM"


class AgeBand(StrEnum):
    YOUTH = "YOUTH"
    ADULT = "ADULT"
    SENIOR = "SENIOR"


class TripStatus(StrEnum):
    ON_TIME = "ON_TIME"
    DELAYED = "DELAYED"
    CANCELLED = "CANCELLED"


class DelayCause(StrEnum):
    SIGNALING = "SIGNALING"
    WEATHER = "WEATHER"
    TRAFFIC = "TRAFFIC"
    TECHNICAL = "TECHNICAL"
    STAFF = "STAFF"


class TravelClass(StrEnum):
    FIRST = "FIRST"
    SECOND = "SECOND"


class FareType(StrEnum):
    STANDARD = "STANDARD"
    DISCOUNT = "DISCOUNT"
    SUBSCRIPTION = "SUBSCRIPTION"


class SalesChannel(StrEnum):
    WEB = "WEB"
    MOBILE_APP = "MOBILE_APP"
    COUNTER = "COUNTER"


class RefundReason(StrEnum):
    DELAY_COMPENSATION = "DELAY_COMPENSATION"
    TRIP_CANCELLED = "TRIP_CANCELLED"
    CUSTOMER_REQUEST = "CUSTOMER_REQUEST"


# ---------------------------------------------------------------- dimensions


class StationDetails(EventData):
    """A train station (dimension)."""

    event_type: ClassVar[str] = "mobility.station.details"
    partition_key: ClassVar[str] = "station_id"

    station_id: str
    station_name: str
    city: str
    region: str
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    platform_count: int = Field(gt=0)


class RouteDetails(EventData):
    """A route between two stations (dimension)."""

    event_type: ClassVar[str] = "mobility.route.details"
    partition_key: ClassVar[str] = "route_id"

    route_id: str
    origin_station_id: str
    destination_station_id: str
    distance_km: float = Field(gt=0)
    scheduled_duration_min: int = Field(gt=0)


class TrainDetails(EventData):
    """A train of the fleet (dimension)."""

    event_type: ClassVar[str] = "mobility.train.details"
    partition_key: ClassVar[str] = "train_id"

    train_id: str
    train_number: str
    train_type: TrainType
    seat_capacity: int = Field(gt=0)
    operator_name: str


class PassengerProfile(EventData):
    """A passenger (dimension). No personal data: generic attributes only."""

    event_type: ClassVar[str] = "mobility.passenger.profile"
    partition_key: ClassVar[str] = "passenger_id"

    passenger_id: str
    loyalty_tier: LoyaltyTier
    age_band: AgeBand
    home_city: str
    created_at: UtcDatetime


# ---------------------------------------------------------------- facts


class TripScheduled(EventData):
    """A trip of a train on a route, on a day."""

    event_type: ClassVar[str] = "mobility.trip.scheduled"
    partition_key: ClassVar[str] = "train_id"

    trip_id: str
    train_id: str
    route_id: str
    origin_station_id: str
    destination_station_id: str
    service_date: date
    scheduled_departure_at: UtcDatetime
    scheduled_arrival_at: UtcDatetime


class TripCompleted(EventData):
    """Outcome of a trip: punctuality, delay, load."""

    event_type: ClassVar[str] = "mobility.trip.completed"
    partition_key: ClassVar[str] = "train_id"

    trip_id: str
    train_id: str
    route_id: str
    trip_status: TripStatus
    actual_departure_at: UtcDatetime | None       # null for a cancelled trip
    actual_arrival_at: UtcDatetime | None         # null for a cancelled trip
    arrival_delay_min: int | None = Field(ge=0)   # null for a cancelled trip
    delay_cause: DelayCause | None                # null for an on-time trip
    passenger_count: int = Field(ge=0)            # on-board count (0 for a cancelled trip)


class TrainPosition(EventData):
    """GPS position of a train during a trip (real time)."""

    event_type: ClassVar[str] = "mobility.train.position"
    partition_key: ClassVar[str] = "train_id"

    train_id: str
    trip_id: str
    next_station_id: str
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    speed_kmh: float = Field(ge=0)


class TicketPurchased(EventData):
    """Sale of a ticket (a sample of the sales, not every seat)."""

    event_type: ClassVar[str] = "mobility.ticket.purchased"
    partition_key: ClassVar[str] = "passenger_id"

    ticket_id: str
    passenger_id: str
    trip_id: str
    route_id: str
    purchased_at: UtcDatetime
    travel_class: TravelClass
    fare_type: FareType
    price_eur: float = Field(ge=0)
    sales_channel: SalesChannel


class PassengerCheckin(EventData):
    """Check-in of a ticket at the origin station."""

    event_type: ClassVar[str] = "mobility.passenger.checkin"
    partition_key: ClassVar[str] = "passenger_id"

    ticket_id: str
    passenger_id: str
    trip_id: str
    station_id: str
    checked_in_at: UtcDatetime


class TicketRefunded(EventData):
    """Refund of a ticket (cancellation, delay compensation or customer request)."""

    event_type: ClassVar[str] = "mobility.ticket.refunded"
    partition_key: ClassVar[str] = "passenger_id"

    refund_id: str
    ticket_id: str
    passenger_id: str
    trip_id: str
    refunded_at: UtcDatetime
    refund_reason: RefundReason
    refund_eur: float = Field(ge=0)


# Publication order: dimensions first, then facts
EVENT_MODELS: tuple[type[EventData], ...] = (
    StationDetails,
    RouteDetails,
    TrainDetails,
    PassengerProfile,
    TripScheduled,
    TripCompleted,
    TrainPosition,
    TicketPurchased,
    PassengerCheckin,
    TicketRefunded,
)
