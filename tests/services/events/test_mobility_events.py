"""Mobility events: every type generated, referential integrity within a call, coherence rules, ids, conventions."""

from collections import defaultdict
from datetime import datetime, timedelta, timezone

import pytest

from app.services.events.mobility import MobilityEventsGenerator
from app.services.events.mobility.models import (
    EVENT_MODELS,
    PassengerCheckin,
    PassengerProfile,
    RefundReason,
    RouteDetails,
    StationDetails,
    TicketPurchased,
    TicketRefunded,
    TrainDetails,
    TrainPosition,
    TrainType,
    TripCompleted,
    TripScheduled,
    TripStatus,
)
from app.services.events.mobility.reference_data import build_reference_data, get_reference_data
from tests.services.events.conventions import assert_follows_conventions

NOW = datetime(2026, 12, 15, 10, 0, tzinfo=timezone.utc)
REF = get_reference_data()
MAX_SPEED_KMH = {TrainType.HIGH_SPEED: 320, TrainType.INTERCITY: 200, TrainType.REGIONAL: 160}


def generate(seed=7, count=35, now=NOW):
    return MobilityEventsGenerator(seed=seed, now=now).generate(count)


def group_by_type(events):
    grouped = defaultdict(list)
    for event in events:
        grouped[type(event)].append(event)
    return grouped


@pytest.fixture(scope="module")
def calls():
    # Several calls so that the rare cases (cancelled trips, long delays) are covered
    return [generate(seed=seed) for seed in range(8)]


@pytest.fixture(scope="module")
def events(calls):
    return [e for call in calls for e in call]


@pytest.fixture(scope="module")
def by_type(events):
    """Every call merged: fine for per-event checks (a trip is identical in every call), not for counts."""
    return group_by_type(events)


def test_every_type_is_generated_with_its_model(by_type):
    assert set(by_type) == set(EVENT_MODELS)


def test_dimensions_are_published_before_facts():
    dimensions = {StationDetails, RouteDetails, TrainDetails, PassengerProfile}
    kinds = [type(e) in dimensions for e in generate()]
    assert kinds == sorted(kinds, reverse=True)


def test_every_foreign_id_points_to_an_event_of_the_call():
    for seed in range(3):
        call = generate(seed=seed)
        ids = defaultdict(set)
        for event in call:
            if isinstance(event, StationDetails):
                ids["station"].add(event.station_id)
            elif isinstance(event, RouteDetails):
                ids["route"].add(event.route_id)
            elif isinstance(event, TrainDetails):
                ids["train"].add(event.train_id)
            elif isinstance(event, PassengerProfile):
                ids["passenger"].add(event.passenger_id)
            elif isinstance(event, TripScheduled):
                ids["trip"].add(event.trip_id)
            elif isinstance(event, TicketPurchased):
                ids["ticket"].add(event.ticket_id)

        for event in call:
            data = event.model_dump()
            for field, kind in (("route_id", "route"), ("train_id", "train"), ("passenger_id", "passenger"),
                                ("trip_id", "trip"), ("ticket_id", "ticket"), ("station_id", "station"),
                                ("origin_station_id", "station"), ("destination_station_id", "station"),
                                ("next_station_id", "station")):
                if field in data:
                    assert data[field] in ids[kind], f"{event.event_type}.{field}"


# ---------------------------------------------------------------- coherence rules

def test_trip_outcomes(by_type):
    trips = {t.trip_id: t for t in by_type[TripScheduled]}
    outcomes = by_type[TripCompleted]
    statuses = [o.trip_status for o in outcomes]
    assert statuses.count(TripStatus.ON_TIME) / len(statuses) > 0.8
    for outcome in outcomes:
        trip = trips[outcome.trip_id]
        assert trip.scheduled_arrival_at < NOW
        if outcome.trip_status == TripStatus.CANCELLED:
            assert outcome.actual_arrival_at is None and outcome.arrival_delay_min is None
            assert outcome.passenger_count == 0 and outcome.delay_cause is not None
            continue
        assert outcome.actual_arrival_at == trip.scheduled_arrival_at + timedelta(minutes=outcome.arrival_delay_min)
        assert (outcome.delay_cause is None) == (outcome.trip_status == TripStatus.ON_TIME)
        assert (outcome.arrival_delay_min <= 5) == (outcome.trip_status == TripStatus.ON_TIME)
        seats = REF.trains[outcome.train_id].seat_capacity
        assert 0.4 * seats - 1 <= outcome.passenger_count <= seats


def test_trip_is_the_same_in_every_call():
    trips = defaultdict(set)
    for seed in range(10):
        for event in generate(seed=seed):
            if isinstance(event, (TripScheduled, TripCompleted)):
                trips[event.trip_id].add(event.model_dump_json(exclude={"event_id", "timestamp"}))
    assert any(len(v) == 2 for v in trips.values())
    assert all(len(v) == 2 for v in trips.values())    # one scheduled + one completed version only


def test_positions(calls, by_type):
    for call in map(group_by_type, calls):
        positions = defaultdict(int)
        for position in call[TrainPosition]:
            positions[position.trip_id] += 1
        for outcome in call[TripCompleted]:
            expected = 0 if outcome.trip_status == TripStatus.CANCELLED else 6
            assert positions[outcome.trip_id] == expected

    trips = {t.trip_id: t for t in by_type[TripScheduled]}
    outcomes = {o.trip_id: o for o in by_type[TripCompleted]}
    for position in by_type[TrainPosition]:
        trip, outcome = trips[position.trip_id], outcomes[position.trip_id]
        origin, destination = REF.stations[trip.origin_station_id], REF.stations[trip.destination_station_id]
        low, high = sorted((origin.latitude, destination.latitude))
        assert low <= position.latitude <= high
        assert outcome.actual_departure_at <= position.timestamp <= outcome.actual_arrival_at
        assert position.speed_kmh <= MAX_SPEED_KMH[REF.trains[position.train_id].train_type]


def test_tickets_and_checkins(calls, by_type):
    for call in map(group_by_type, calls):
        tickets_per_trip = defaultdict(int)
        for ticket in call[TicketPurchased]:
            tickets_per_trip[ticket.trip_id] += 1
        assert all(5 <= n <= 30 for n in tickets_per_trip.values())

    trips = {t.trip_id: t for t in by_type[TripScheduled]}
    cancelled = {o.trip_id for o in by_type[TripCompleted] if o.trip_status == TripStatus.CANCELLED}
    for ticket in by_type[TicketPurchased]:
        assert ticket.purchased_at < trips[ticket.trip_id].scheduled_departure_at

    tickets = {t.ticket_id: t for t in by_type[TicketPurchased]}
    for checkin in by_type[PassengerCheckin]:
        trip = trips[checkin.trip_id]
        assert checkin.trip_id not in cancelled
        assert checkin.station_id == trip.origin_station_id
        assert timedelta(minutes=2) <= trip.scheduled_departure_at - checkin.checked_in_at <= timedelta(minutes=30)
        assert tickets[checkin.ticket_id].passenger_id == checkin.passenger_id
    ran = [t for t in tickets.values() if t.trip_id not in cancelled]
    assert 0.9 < len(by_type[PassengerCheckin]) / len(ran) < 0.99


def test_refunds(by_type):
    outcomes = {o.trip_id: o for o in by_type[TripCompleted]}
    tickets = {t.ticket_id: t for t in by_type[TicketPurchased]}
    refunds = {r.ticket_id: r for r in by_type[TicketRefunded]}
    assert {r.refund_reason for r in refunds.values()} >= {RefundReason.TRIP_CANCELLED, RefundReason.DELAY_COMPENSATION}

    for ticket in tickets.values():
        outcome = outcomes[ticket.trip_id]
        refund = refunds.get(ticket.ticket_id)
        if outcome.trip_status == TripStatus.CANCELLED:
            assert refund.refund_reason == RefundReason.TRIP_CANCELLED and refund.refund_eur == ticket.price_eur
        elif outcome.arrival_delay_min >= 30:
            share = 0.5 if outcome.arrival_delay_min >= 60 else 0.25
            assert refund.refund_reason == RefundReason.DELAY_COMPENSATION
            assert refund.refund_eur == pytest.approx(ticket.price_eur * share, abs=0.006)
            assert refund.refunded_at > outcome.actual_arrival_at
        elif refund is not None:
            assert refund.refund_reason == RefundReason.CUSTOMER_REQUEST
        if refund is not None:
            assert ticket.purchased_at < refund.refunded_at <= NOW


# ---------------------------------------------------------------- ids and determinism

def test_reference_data_is_deterministic():
    assert build_reference_data() == build_reference_data() == REF
    assert (len(REF.stations), len(REF.routes), len(REF.trains), len(REF.passengers)) == (30, 25, 40, 3000)
    for route in REF.routes.values():
        assert REF.stations[route.origin_station_id].city != REF.stations[route.destination_station_id].city


def test_different_seeds_give_the_same_dimension_ids():
    def stations(call):
        return {e.station_id: e.model_dump(exclude={"event_id"}) for e in call if isinstance(e, StationDetails)}

    first, second = stations(generate(seed=1)), stations(generate(seed=2))
    common = first.keys() & second.keys()
    assert common
    assert all(first[sid] == second[sid] for sid in common)


def test_same_seed_gives_same_events():
    assert generate(seed=42) == generate(seed=42)
    later = generate(seed=42, now=NOW + timedelta(minutes=5))
    assert [e.event_id for e in later] == [e.event_id for e in generate(seed=42)]


def test_naming_conventions(events):
    for event in events:
        assert_follows_conventions(event)


def test_max_count_stays_under_5000_records():
    for seed in range(10):
        assert len(generate(seed=seed, count=MobilityEventsGenerator.max_count)) < 5000
