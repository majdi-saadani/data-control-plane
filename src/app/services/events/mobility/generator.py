"""MobilityEventsGenerator: one function per mobility event type, chained by generate().

`count` = number of trips of the call. Generation order (catalogue):
trips -> outcomes -> positions -> tickets -> check-ins -> refunds -> dimensions of the entities used
above. Published order: dimensions first, then facts.

A trip id is composed (TRP-<YYYYMMDD>-<train no>), so the trip's route, timetable and outcome are drawn
from `stable_rng(trip_id)`: two calls emitting the same trip agree on it. Tickets, check-ins and refunds
are drawn from the call's seeded rng.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone

from app.services.events.base import DomainEventsGenerator, EventData
from app.services.events.mobility.models import (
    EVENT_MODELS,
    DelayCause,
    FareType,
    PassengerCheckin,
    PassengerProfile,
    RefundReason,
    RouteDetails,
    SalesChannel,
    StationDetails,
    TicketPurchased,
    TicketRefunded,
    TrainDetails,
    TrainPosition,
    TrainType,
    TravelClass,
    TripCompleted,
    TripScheduled,
    TripStatus,
)
from app.services.events.mobility.reference_data import MobilityReferenceData, get_reference_data

# Trips run between 2 and 15 days ago: every trip is over (arrival, refunds) when the call happens
SERVICE_DAYS_BACK = range(2, 16)
POSITIONS_PER_TRIP = 6
TICKETS_PER_TRIP = (5, 30)
CHECKIN_RATIO = 0.95
CUSTOMER_REQUEST_REFUND_RATIO = 0.01
CUSTOMER_REQUEST_FEE = 0.10                       # 10% kept on a refund asked by the passenger
MAX_SPEED_KMH = {TrainType.HIGH_SPEED: 320, TrainType.INTERCITY: 200, TrainType.REGIONAL: 160}
PRICE_PER_KM_EUR = {TravelClass.SECOND: 0.10, TravelClass.FIRST: 0.16}
FARE_FACTOR = {FareType.STANDARD: 1.0, FareType.DISCOUNT: 0.7, FareType.SUBSCRIPTION: 0.5}

# At most ~130 records per trip (2 trip events, 6 positions, 30 tickets, 30 check-ins or refunds,
# 30 passenger profiles, 4 dimensions): 35 x 130 < 5000
MAX_TRIPS = 35


class MobilityEventsGenerator(DomainEventsGenerator):
    """Linked mobility events of `count` trips (~60 records per trip).

    Dimension ids (STA-, RTE-, TRN-, PAX-) are the same in every call. No anomaly is defined yet.
    """

    domain = "mobility"
    event_models = EVENT_MODELS
    max_count = MAX_TRIPS

    def __init__(self, seed: int | None = None, *, now: datetime | None = None, inject_anomalies: bool = False,
                 reference: MobilityReferenceData | None = None) -> None:
        # No anomaly is defined for mobility yet: the flag is accepted and ignored
        super().__init__(seed, now=now, inject_anomalies=inject_anomalies)
        self.ref = reference or get_reference_data()

    def generate(self, count: int) -> list[EventData]:
        trips = self.trip_scheduled(count)
        outcomes = self.trip_completed(trips)
        positions = self.train_position(trips, outcomes)
        tickets = self.ticket_purchased(trips)
        checkins = self.passenger_checkin(tickets, trips, outcomes)
        refunds = self.ticket_refunded(tickets, trips, outcomes)

        stations = self.station_details(trips)
        routes = self.route_details(trips)
        trains = self.train_details(trips)
        passengers = self.passenger_profile(tickets)
        return [*stations, *routes, *trains, *passengers,
                *trips, *outcomes, *positions, *tickets, *checkins, *refunds]

    # ================================================================== facts

    def trip_scheduled(self, count: int) -> list[TripScheduled]:
        """`count` distinct (train, day) trips; route and timetable fixed per trip id."""
        today = self.now().date()
        slots = [(train_id, today - timedelta(days=d)) for train_id in sorted(self.ref.trains) for d in SERVICE_DAYS_BACK]
        events = []
        for train_id, service_date in self.rng.sample(slots, min(count, len(slots))):
            trip_id = f"TRP-{service_date:%Y%m%d}-{train_id.removeprefix('TRN-')}"
            rng = self.stable_rng(trip_id)
            route = rng.choice(sorted(self.ref.routes.values(), key=lambda r: r.route_id))
            departure_at = datetime.combine(service_date, time(rng.randint(5, 20), rng.choice(range(0, 60, 5))),
                                            tzinfo=timezone.utc)
            events.append(TripScheduled(
                event_id=self.new_event_id(),
                # Timetable published the day before
                timestamp=datetime.combine(service_date - timedelta(days=1), time(0), tzinfo=timezone.utc),
                trip_id=trip_id,
                train_id=train_id,
                route_id=route.route_id,
                origin_station_id=route.origin_station_id,
                destination_station_id=route.destination_station_id,
                service_date=service_date,
                scheduled_departure_at=departure_at,
                scheduled_arrival_at=departure_at + timedelta(minutes=route.scheduled_duration_min),
            ))
        return events

    def trip_completed(self, trips: list[TripScheduled]) -> list[TripCompleted]:
        """~90% ON_TIME (<= 5 min), 8% DELAYED, 2% CANCELLED; fixed per trip id."""
        events = []
        for trip in trips:
            rng = self.stable_rng(trip.trip_id, "outcome")
            seats = self.ref.trains[trip.train_id].seat_capacity
            draw = rng.random()
            if draw < 0.98:
                if draw < 0.90:
                    status, delay_min, cause = TripStatus.ON_TIME, rng.randint(0, 5), None
                else:
                    delay_min = rng.choices((rng.randint(6, 29), rng.randint(30, 59), rng.randint(60, 120)),
                                            weights=(60, 25, 15))[0]
                    status, cause = TripStatus.DELAYED, rng.choice(list(DelayCause))
                departure_delay = timedelta(minutes=round(delay_min * rng.uniform(0.3, 1.0)))
                arrival_at = trip.scheduled_arrival_at + timedelta(minutes=delay_min)
                events.append(TripCompleted(
                    event_id=self.new_event_id(),
                    timestamp=arrival_at,
                    trip_id=trip.trip_id,
                    train_id=trip.train_id,
                    route_id=trip.route_id,
                    trip_status=status,
                    actual_departure_at=trip.scheduled_departure_at + departure_delay,
                    actual_arrival_at=arrival_at,
                    arrival_delay_min=delay_min,
                    delay_cause=cause,
                    passenger_count=round(seats * rng.uniform(0.4, 1.0)),
                ))
            else:
                events.append(TripCompleted(
                    event_id=self.new_event_id(),
                    timestamp=trip.scheduled_departure_at,
                    trip_id=trip.trip_id,
                    train_id=trip.train_id,
                    route_id=trip.route_id,
                    trip_status=TripStatus.CANCELLED,
                    actual_departure_at=None,
                    actual_arrival_at=None,
                    arrival_delay_min=None,
                    delay_cause=rng.choice(list(DelayCause)),
                    passenger_count=0,
                ))
        return events

    def train_position(self, trips: list[TripScheduled], outcomes: list[TripCompleted]) -> list[TrainPosition]:
        """6 positions per trip that ran, on the origin -> destination segment, interpolated by time."""
        outcome_by_trip = {o.trip_id: o for o in outcomes}
        events = []
        for trip in trips:
            outcome = outcome_by_trip[trip.trip_id]
            if outcome.trip_status == TripStatus.CANCELLED:
                continue
            origin = self.ref.stations[trip.origin_station_id]
            destination = self.ref.stations[trip.destination_station_id]
            max_speed = MAX_SPEED_KMH[self.ref.trains[trip.train_id].train_type]
            duration = outcome.actual_arrival_at - outcome.actual_departure_at
            for i in range(POSITIONS_PER_TRIP):
                progress = (i + self.rng.uniform(0.1, 0.9)) / POSITIONS_PER_TRIP
                near_station = progress < 0.08 or progress > 0.92
                speed = max_speed * (self.rng.uniform(0.2, 0.5) if near_station else self.rng.uniform(0.7, 1.0))
                events.append(TrainPosition(
                    event_id=self.new_event_id(),
                    timestamp=outcome.actual_departure_at + duration * progress,
                    train_id=trip.train_id,
                    trip_id=trip.trip_id,
                    next_station_id=destination.station_id,
                    latitude=round(origin.latitude + (destination.latitude - origin.latitude) * progress, 6),
                    longitude=round(origin.longitude + (destination.longitude - origin.longitude) * progress, 6),
                    speed_kmh=round(speed, 1),
                ))
        return events

    def ticket_purchased(self, trips: list[TripScheduled]) -> list[TicketPurchased]:
        """A sample of 5 to 30 tickets per trip, bought before departure."""
        passenger_ids = sorted(self.ref.passengers)
        events = []
        for trip in trips:
            distance_km = self.ref.routes[trip.route_id].distance_km
            for passenger_id in self.rng.sample(passenger_ids, self.rng.randint(*TICKETS_PER_TRIP)):
                travel_class = TravelClass.FIRST if self.rng.random() < 0.2 else TravelClass.SECOND
                fare_type = self.rng.choices(list(FareType), weights=(60, 30, 10))[0]
                price = distance_km * PRICE_PER_KM_EUR[travel_class] * FARE_FACTOR[fare_type]
                purchased_at = trip.scheduled_departure_at - timedelta(minutes=self.rng.randint(30, 30 * 24 * 60))
                events.append(TicketPurchased(
                    event_id=self.new_event_id(),
                    timestamp=purchased_at,
                    ticket_id=self.new_fact_id("TKT"),
                    passenger_id=passenger_id,
                    trip_id=trip.trip_id,
                    route_id=trip.route_id,
                    purchased_at=purchased_at,
                    travel_class=travel_class,
                    fare_type=fare_type,
                    price_eur=round(max(price * self.rng.uniform(0.9, 1.2), 5.0), 2),
                    sales_channel=self.rng.choices(list(SalesChannel), weights=(45, 45, 10))[0],
                ))
        return events

    def passenger_checkin(self, tickets: list[TicketPurchased], trips: list[TripScheduled],
                          outcomes: list[TripCompleted]) -> list[PassengerCheckin]:
        """~95% of the tickets of trips that ran, at the origin station, 30 to 2 minutes before departure."""
        trip_by_id = {t.trip_id: t for t in trips}
        cancelled = {o.trip_id for o in outcomes if o.trip_status == TripStatus.CANCELLED}
        events = []
        for ticket in tickets:
            if ticket.trip_id in cancelled or self.rng.random() >= CHECKIN_RATIO:
                continue
            trip = trip_by_id[ticket.trip_id]
            checked_in_at = trip.scheduled_departure_at - timedelta(seconds=self.rng.randint(2 * 60, 30 * 60))
            events.append(PassengerCheckin(
                event_id=self.new_event_id(),
                timestamp=checked_in_at,
                ticket_id=ticket.ticket_id,
                passenger_id=ticket.passenger_id,
                trip_id=ticket.trip_id,
                station_id=trip.origin_station_id,
                checked_in_at=checked_in_at,
            ))
        return events

    def ticket_refunded(self, tickets: list[TicketPurchased], trips: list[TripScheduled],
                        outcomes: list[TripCompleted]) -> list[TicketRefunded]:
        """Cancelled trip: full refund. Delay >= 30 min: 25% (30-59) or 50% (60+). Else ~1% on request."""
        trip_by_id = {t.trip_id: t for t in trips}
        outcome_by_trip = {o.trip_id: o for o in outcomes}
        events = []
        for ticket in tickets:
            trip, outcome = trip_by_id[ticket.trip_id], outcome_by_trip[ticket.trip_id]
            if outcome.trip_status == TripStatus.CANCELLED:
                reason, refund_eur = RefundReason.TRIP_CANCELLED, ticket.price_eur
                refunded_at = self._after(trip.scheduled_departure_at)
            elif outcome.arrival_delay_min >= 30:
                share = 0.5 if outcome.arrival_delay_min >= 60 else 0.25
                reason, refund_eur = RefundReason.DELAY_COMPENSATION, round(ticket.price_eur * share, 2)
                refunded_at = self._after(outcome.actual_arrival_at)
            elif self.rng.random() < CUSTOMER_REQUEST_REFUND_RATIO:
                reason = RefundReason.CUSTOMER_REQUEST
                refund_eur = round(ticket.price_eur * (1 - CUSTOMER_REQUEST_FEE), 2)
                # Asked between the purchase and the departure
                window = (trip.scheduled_departure_at - ticket.purchased_at).total_seconds()
                refunded_at = ticket.purchased_at + timedelta(seconds=self.rng.uniform(0.1, 0.9) * window)
            else:
                continue
            events.append(TicketRefunded(
                event_id=self.new_event_id(),
                timestamp=refunded_at,
                refund_id=self.new_fact_id("REF"),
                ticket_id=ticket.ticket_id,
                passenger_id=ticket.passenger_id,
                trip_id=ticket.trip_id,
                refunded_at=refunded_at,
                refund_reason=reason,
                refund_eur=refund_eur,
            ))
        return events

    # ================================================================== dimensions (entities used above)

    def station_details(self, trips: list[TripScheduled]) -> list[StationDetails]:
        station_ids = dict.fromkeys(sid for t in trips for sid in (t.origin_station_id, t.destination_station_id))
        return [
            StationDetails(
                event_id=self.new_event_id(),
                timestamp=self.now(),
                station_id=s.station_id,
                station_name=s.station_name,
                city=s.city,
                region=s.region,
                latitude=s.latitude,
                longitude=s.longitude,
                platform_count=s.platform_count,
            )
            for s in (self.ref.stations[sid] for sid in station_ids)
        ]

    def route_details(self, trips: list[TripScheduled]) -> list[RouteDetails]:
        return [
            RouteDetails(
                event_id=self.new_event_id(),
                timestamp=self.now(),
                route_id=r.route_id,
                origin_station_id=r.origin_station_id,
                destination_station_id=r.destination_station_id,
                distance_km=r.distance_km,
                scheduled_duration_min=r.scheduled_duration_min,
            )
            for r in (self.ref.routes[rid] for rid in dict.fromkeys(t.route_id for t in trips))
        ]

    def train_details(self, trips: list[TripScheduled]) -> list[TrainDetails]:
        return [
            TrainDetails(
                event_id=self.new_event_id(),
                timestamp=self.now(),
                train_id=t.train_id,
                train_number=t.train_number,
                train_type=t.train_type,
                seat_capacity=t.seat_capacity,
                operator_name=t.operator_name,
            )
            for t in (self.ref.trains[tid] for tid in dict.fromkeys(trip.train_id for trip in trips))
        ]

    def passenger_profile(self, tickets: list[TicketPurchased]) -> list[PassengerProfile]:
        return [
            PassengerProfile(
                event_id=self.new_event_id(),
                timestamp=self.now(),
                passenger_id=p.passenger_id,
                loyalty_tier=p.loyalty_tier,
                age_band=p.age_band,
                home_city=p.home_city,
                created_at=p.created_at,
            )
            for p in (self.ref.passengers[pid] for pid in dict.fromkeys(t.passenger_id for t in tickets))
        ]

    # ================================================================== helpers

    def _after(self, moment: datetime) -> datetime:
        """A moment between 10 minutes and 3 days after `moment`, never after now."""
        latest = min(moment + timedelta(days=3), self.now())
        span = max((latest - moment).total_seconds(), 600)
        return moment + timedelta(seconds=self.rng.uniform(600, span))
