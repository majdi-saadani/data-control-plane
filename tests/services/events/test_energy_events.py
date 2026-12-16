"""Energy events: every type generated, referential integrity within a call, coherence rules, ids, conventions."""

from collections import defaultdict
from datetime import datetime, timedelta, timezone

import pytest

from app.services.events.energy import EnergyEventsGenerator
from app.services.events.energy.models import (
    EVENT_MODELS,
    ContractOffer,
    ContractStatus,
    ContractTerminated,
    ContractUser,
    CustomerProfile,
    InvoiceIssued,
    LocationDetails,
    Measurement,
    MeterDetails,
    MeterType,
    OutageCause,
    OutageReported,
    PaymentReceived,
    ReadingType,
    SensorStatus,
    UsageConsumption,
)
from app.services.events.energy.reference_data import build_reference_data, get_reference_data
from tests.services.events.conventions import assert_follows_conventions

NOW = datetime(2026, 12, 15, 10, 0, tzinfo=timezone.utc)
REF = get_reference_data()


def generate(seed=7, count=300, now=NOW):
    return EnergyEventsGenerator(seed=seed, now=now).generate(count)


@pytest.fixture(scope="module")
def events():
    return generate()


@pytest.fixture(scope="module")
def by_type(events):
    grouped = defaultdict(list)
    for event in events:
        grouped[type(event)].append(event)
    return grouped


def test_every_type_is_generated_with_its_model(events, by_type):
    assert set(by_type) == set(EVENT_MODELS)
    for event in events:
        assert type(event) in EVENT_MODELS
        assert event.event_type.startswith("energy.")


def test_dimensions_are_published_before_facts(events):
    dimensions = {CustomerProfile, LocationDetails, MeterDetails, ContractUser}
    kinds = [type(e) in dimensions for e in events]
    assert kinds == sorted(kinds, reverse=True)


def test_every_foreign_id_points_to_an_event_of_the_call(by_type):
    customers = {e.customer_id for e in by_type[CustomerProfile]}
    locations = {e.location_id for e in by_type[LocationDetails]}
    meters = {e.meter_id for e in by_type[MeterDetails]}
    contracts = {e.contract_id: e for e in by_type[ContractUser]}
    invoices = {e.invoice_id: e for e in by_type[InvoiceIssued]}

    for loc in by_type[LocationDetails]:
        assert loc.customer_id in customers
    for meter in by_type[MeterDetails]:
        assert meter.location_id in locations and meter.customer_id in customers
    for contract in contracts.values():
        assert {contract.customer_id, contract.meter_id, contract.location_id} <= customers | meters | locations
    for fact in by_type[UsageConsumption] + by_type[InvoiceIssued] + by_type[PaymentReceived] + by_type[ContractTerminated]:
        assert fact.contract_id in contracts
        assert fact.customer_id == contracts[fact.contract_id].customer_id
    for usage in by_type[UsageConsumption]:
        assert (usage.meter_id, usage.location_id) == (contracts[usage.contract_id].meter_id,
                                                       contracts[usage.contract_id].location_id)
    for payment in by_type[PaymentReceived]:
        assert payment.invoice_id in invoices
    for outage in by_type[OutageReported]:
        assert {outage.location_id, outage.meter_id, outage.customer_id} <= locations | meters | customers


# ---------------------------------------------------------------- coherence rules

def test_seven_daily_readings_per_active_contract(by_type):
    readings = defaultdict(list)
    for usage in by_type[UsageConsumption]:
        readings[usage.contract_id].append(usage.usage_date)
    for contract in by_type[ContractUser]:
        expected = 7 if contract.status == ContractStatus.ACTIVE else 0
        assert len(set(readings[contract.contract_id])) == expected
    assert max(d for days in readings.values() for d in days) < NOW.date()


def test_consumption_values(by_type):
    contracts = {e.contract_id: e for e in by_type[ContractUser]}
    for usage in by_type[UsageConsumption]:
        if contracts[usage.contract_id].offer == ContractOffer.PEAK_OFFPEAK:
            assert usage.peak_kwh + usage.offpeak_kwh == pytest.approx(usage.total_kwh, abs=0.011)
        else:
            assert usage.peak_kwh is None and usage.offpeak_kwh is None
        customer = REF.customers[usage.customer_id]
        if customer.segment == "RESIDENTIAL":
            assert 5 <= usage.total_kwh <= 40


def test_estimated_readings_depend_on_meter_type(by_type):
    meters = {m.meter_id: m.meter_type for m in by_type[MeterDetails]}
    share = {}
    for meter_type in MeterType:
        readings = [u for u in by_type[UsageConsumption] if meters[u.meter_id] == meter_type]
        share[meter_type] = sum(u.reading_type == ReadingType.ESTIMATED for u in readings) / len(readings)
    assert share[MeterType.SMART] < 0.08
    assert 0.25 < share[MeterType.LEGACY] < 0.55


def test_invoice_matches_last_month_consumption():
    generator = EnergyEventsGenerator(seed=1, now=NOW)
    invoices = [e for e in generator.generate(20) if isinstance(e, InvoiceIssued)]
    assert invoices
    for invoice in invoices:
        assert invoice.billing_month == "2026-11"
        assert invoice.invoice_id == f"INV-{invoice.contract_id.removeprefix('CTR-')}-202611"
        contract = REF.contracts[invoice.contract_id]
        days = [datetime(2026, 11, 1).date() + timedelta(days=d) for d in range(30)]
        assert invoice.billed_kwh == pytest.approx(sum(generator._daily_reading(contract, d)[0] for d in days), abs=0.01)
        assert invoice.amount_eur == pytest.approx(invoice.amount_excl_tax_eur + invoice.tax_eur, abs=0.001)
        assert invoice.tax_eur == pytest.approx(invoice.amount_excl_tax_eur * 0.2, abs=0.006)
        assert invoice.issued_at <= NOW


def test_payments(by_type):
    invoices = {e.invoice_id: e for e in by_type[InvoiceIssued]}
    payments = by_type[PaymentReceived]
    assert 0.8 < len(payments) / len(invoices) < 0.97
    for payment in payments:
        invoice = invoices[payment.invoice_id]
        assert invoice.issued_at <= payment.paid_at <= NOW
        assert payment.amount_eur == invoice.amount_eur
        assert payment.payment_id.startswith("PAY-")


def test_terminations(by_type):
    contracts = {e.contract_id: e for e in by_type[ContractUser]}
    terminated = {cid for cid, c in contracts.items() if c.status == ContractStatus.TERMINATED}
    assert terminated == {e.contract_id for e in by_type[ContractTerminated]}
    for event in by_type[ContractTerminated]:
        contract = contracts[event.contract_id]
        assert contract.end_date == event.terminated_at.date()
        months = (contract.end_date.year - contract.start_date.year) * 12 + contract.end_date.month - contract.start_date.month
        assert event.tenure_months in (months, months - 1)
    for contract in contracts.values():
        assert (contract.end_date is None) == (contract.status == ContractStatus.ACTIVE)


def test_outages(by_type):
    outages = by_type[OutageReported]
    assert 0 < len(outages) < 0.1 * len(by_type[ContractUser])
    for outage in outages:
        assert outage.is_planned == (outage.outage_cause == OutageCause.MAINTENANCE)
        assert outage.ended_at - outage.started_at == timedelta(minutes=outage.duration_min)
        assert outage.ended_at <= NOW
        assert outage.outage_id.startswith("OUT-")


# ---------------------------------------------------------------- ids and determinism

def test_measurements_have_no_anomaly_by_default(by_type):
    measurements = by_type[Measurement]
    assert len(measurements) == 300
    assert len({m.event_id for m in measurements}) == 300
    assert all(m.measurements.power_kw > 0 and m.status == SensorStatus.OK for m in measurements)
    assert all(NOW - timedelta(hours=1) <= m.timestamp <= NOW for m in measurements)


def test_measurements_with_anomalies():
    measurements = [e for e in EnergyEventsGenerator(seed=3, now=NOW, inject_anomalies=True).generate(100)
                    if isinstance(e, Measurement)]
    assert len(measurements) == 100
    assert len({m.event_id for m in measurements}) == 85                     # 15% exact duplicates
    negatives = [m for m in measurements if m.measurements.power_kw < 0]
    assert negatives and all(m.status == SensorStatus.FAULT for m in negatives)
    # Anomalies only touch measurements: the other types are identical
    others = [e for e in EnergyEventsGenerator(seed=3, now=NOW).generate(100) if not isinstance(e, Measurement)]
    assert others and all(not isinstance(e, Measurement) for e in others)


def test_measurement_json_is_the_consumer_contract():
    [measurement] = [e for e in EnergyEventsGenerator(seed=1, now=NOW).generate(1) if isinstance(e, Measurement)]
    data = measurement.to_dict()
    assert set(data) == {"event_id", "timestamp", "sensor_id", "site_id", "measurements", "temperature_c", "status"}
    assert set(data["measurements"]) == {"power_kw", "energy_kwh", "voltage_v", "current_a", "frequency_hz"}
    assert data["timestamp"].endswith("Z")


def test_reference_data_is_deterministic():
    assert build_reference_data() == build_reference_data() == REF
    assert len(REF.customers) == 500 and len(REF.locations) == 600
    assert "CTR-000042" in REF.contracts and REF.contracts["CTR-000042"].meter_id == "MTR-000042"
    terminated = sum(c.status == ContractStatus.TERMINATED for c in REF.contracts.values())
    assert 0.04 < terminated / len(REF.contracts) < 0.12


def test_different_seeds_give_the_same_dimension_ids():
    first, second = generate(seed=1), generate(seed=2)
    first_contracts = {e.contract_id: e for e in first if isinstance(e, ContractUser)}
    second_contracts = {e.contract_id: e for e in second if isinstance(e, ContractUser)}
    common = first_contracts.keys() & second_contracts.keys()
    assert common
    for contract_id in common:
        assert first_contracts[contract_id].model_dump(exclude={"event_id"}) == \
               second_contracts[contract_id].model_dump(exclude={"event_id"})
    assert set(first_contracts) | set(second_contracts) <= set(REF.contracts)


def test_same_seed_gives_same_events():
    assert generate(seed=42, count=50) == generate(seed=42, count=50)
    later = generate(seed=42, count=50, now=NOW + timedelta(minutes=5))
    assert [e.event_id for e in later] == [e.event_id for e in generate(seed=42, count=50)]


def test_naming_conventions(events):
    for event in events:
        assert_follows_conventions(event)


def test_max_count_stays_under_5000_records():
    for seed in range(5):
        assert len(generate(seed=seed, count=EnergyEventsGenerator.max_count)) < 5000
