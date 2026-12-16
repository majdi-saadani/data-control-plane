"""EnergyEventsGenerator: one function per energy event type, chained by generate().

`count` = number of contracts sampled for the call, and number of sensor measurements.
Generation order (catalogue): usage (7 days) -> invoice (last month) -> payment -> termination ->
outage -> sensor measurements -> dimensions of the entities used above.
Published order: dimensions first, then facts.

With `inject_anomalies`, ~15% of the measurements are exact duplicates and ~15% carry a negative
power (status FAULT), to exercise the consumer Lambda's dedup and filtering.

The daily reading of a meter is drawn from `stable_rng(meter_id, day)`: two calls covering the same
day emit the same reading, and the monthly invoice is the sum of those readings.
"""

from __future__ import annotations

import calendar
import math
from datetime import date, datetime, time, timedelta, timezone

from app.services.events.base import DomainEventsGenerator, EventData
from app.services.events.energy.models import (
    EVENT_MODELS,
    ContractOffer,
    ContractStatus,
    ContractTerminated,
    ContractUser,
    CustomerProfile,
    CustomerSegment,
    HousingType,
    ElectricalReadings,
    InvoiceIssued,
    LocationDetails,
    Measurement,
    MeterDetails,
    MeterType,
    OutageCause,
    OutageReported,
    PaymentMethod,
    PaymentReceived,
    ReadingType,
    SensorStatus,
    TerminationReason,
    UsageConsumption,
)
from app.services.events.energy.reference_data import (
    SITE_BY_SENSOR,
    Contract,
    EnergyReferenceData,
    get_reference_data,
)

USAGE_DAYS = 7
SEASON_FACTOR = {1: 1.5, 2: 1.4, 3: 1.2, 4: 1.0, 5: 0.85, 6: 0.75,
                 7: 0.75, 8: 0.75, 9: 0.85, 10: 1.0, 11: 1.25, 12: 1.45}
KWH_PER_M2_PER_DAY = {HousingType.APARTMENT: 0.16, HousingType.HOUSE: 0.13,
                      HousingType.OFFICE: 0.25, HousingType.SHOP: 0.35}
RESIDENTIAL_DAILY_KWH = (5.0, 40.0)
ESTIMATED_RATIO = {MeterType.SMART: 0.02, MeterType.LEGACY: 0.40}

PRICE_PER_KWH_EUR = {ContractOffer.BASE: 0.25, ContractOffer.DYNAMIC: 0.23}
PEAK_PRICE_PER_KWH_EUR = 0.27
OFFPEAK_PRICE_PER_KWH_EUR = 0.21
MONTHLY_FEE_PER_KVA_EUR = 1.6
TAX_RATE = 0.20
PAYMENT_DUE_DAYS = 15
PAID_RATIO = 0.90
OUTAGE_RATIO = 0.03

DUPLICATE_RATIO = 0.15      # measurements re-emitted as exact copies (inject_anomalies only)
NEGATIVE_RATIO = 0.15       # measurements with a negative power (inject_anomalies only)

# 15 records per contract at most (4 dimensions + 7 readings + invoice + payment + outage + 1 measurement):
# 330 x 15 < 5000
MAX_CONTRACTS = 330


def _month_bounds(any_day: date) -> tuple[date, date]:
    first = any_day.replace(day=1)
    return first, first.replace(day=calendar.monthrange(first.year, first.month)[1])


def _midnight(day: date) -> datetime:
    return datetime.combine(day, time(0), tzinfo=timezone.utc)


def _months_between(start: date, end: date) -> int:
    return (end.year - start.year) * 12 + end.month - start.month - (1 if end.day < start.day else 0)


class EnergyEventsGenerator(DomainEventsGenerator):
    """Linked energy events of `count` contracts (~15 records per contract), plus `count` sensor measurements.

    Dimension ids (CUST-, LOC-, MTR-, CTR-) are the same in every call. `energy.measurement` is the
    only type stored by the consumer Lambda; `inject_anomalies` adds ~15% duplicate and ~15% negative
    measurements to exercise its dedup and filtering.
    """

    domain = "energy"
    event_models = EVENT_MODELS
    max_count = MAX_CONTRACTS

    def __init__(self, seed: int | None = None, *, now: datetime | None = None, inject_anomalies: bool = False,
                 reference: EnergyReferenceData | None = None) -> None:
        super().__init__(seed, now=now, inject_anomalies=inject_anomalies)
        self.ref = reference or get_reference_data()

    def generate(self, count: int) -> list[EventData]:
        contracts = self.rng.sample(sorted(self.ref.contracts.values(), key=lambda c: c.contract_id),
                                    min(count, len(self.ref.contracts)))
        active = [c for c in contracts if c.status == ContractStatus.ACTIVE]

        usages = self.usage_consumption(active)
        invoices = self.invoice_issued(active)
        payments = self.payment_received(invoices)
        terminations = self.contract_terminated([c for c in contracts if c.status == ContractStatus.TERMINATED])
        outages = self.outage_reported(active)
        measurements = self.measurement(count)

        customers = self.customer_profile(contracts)
        locations = self.location_details(contracts)
        meters = self.meter_details(contracts)
        contract_events = self.contract_user(contracts)
        return [*customers, *locations, *meters, *contract_events,
                *usages, *invoices, *payments, *terminations, *outages, *measurements]

    # ================================================================== facts

    def usage_consumption(self, contracts: list[Contract]) -> list[UsageConsumption]:
        """One reading per active contract and day, over the last 7 full days."""
        today = self.now().date()
        events = []
        for contract in contracts:
            for days_back in range(USAGE_DAYS, 0, -1):
                day = today - timedelta(days=days_back)
                total_kwh, peak_kwh, offpeak_kwh, reading_type = self._daily_reading(contract, day)
                events.append(UsageConsumption(
                    event_id=self.new_event_id(),
                    timestamp=_midnight(day + timedelta(days=1)) + timedelta(hours=2),  # read the night after
                    contract_id=contract.contract_id,
                    customer_id=contract.customer_id,
                    meter_id=contract.meter_id,
                    location_id=contract.location_id,
                    usage_date=day,
                    total_kwh=total_kwh,
                    peak_kwh=peak_kwh,
                    offpeak_kwh=offpeak_kwh,
                    reading_type=reading_type,
                ))
        return events

    def invoice_issued(self, contracts: list[Contract]) -> list[InvoiceIssued]:
        """Last month's invoice of each active contract: billed_kwh = sum of that month's daily readings."""
        current_month_start, _ = _month_bounds(self.now().date())
        month_start, month_end = _month_bounds(current_month_start - timedelta(days=1))
        # Issued at the start of the current month, never after now
        latest = min(timedelta(days=3), self.now() - _midnight(current_month_start))

        events = []
        for contract in contracts:
            days = [month_start + timedelta(days=d) for d in range((month_end - month_start).days + 1)]
            readings = [self._daily_reading(contract, day) for day in days]
            billed_kwh = round(sum(r[0] for r in readings), 2)
            if contract.offer == ContractOffer.PEAK_OFFPEAK:
                energy_eur = (sum(r[1] for r in readings) * PEAK_PRICE_PER_KWH_EUR
                              + sum(r[2] for r in readings) * OFFPEAK_PRICE_PER_KWH_EUR)
            else:
                energy_eur = billed_kwh * PRICE_PER_KWH_EUR[contract.offer]
            amount_excl_tax_eur = round(energy_eur + contract.subscribed_power_kva * MONTHLY_FEE_PER_KVA_EUR, 2)
            tax_eur = round(amount_excl_tax_eur * TAX_RATE, 2)
            issued_at = _midnight(current_month_start) + timedelta(
                seconds=self.rng.randint(0, int(latest.total_seconds())))
            events.append(InvoiceIssued(
                event_id=self.new_event_id(),
                timestamp=issued_at,
                invoice_id=f"INV-{contract.contract_id.removeprefix('CTR-')}-{month_start:%Y%m}",
                contract_id=contract.contract_id,
                customer_id=contract.customer_id,
                billing_month=f"{month_start:%Y-%m}",
                billed_kwh=billed_kwh,
                amount_excl_tax_eur=amount_excl_tax_eur,
                tax_eur=tax_eur,
                amount_eur=round(amount_excl_tax_eur + tax_eur, 2),
                issued_at=issued_at,
                due_date=issued_at.date() + timedelta(days=PAYMENT_DUE_DAYS),
            ))
        return events

    def payment_received(self, invoices: list[InvoiceIssued]) -> list[PaymentReceived]:
        """About 90% of invoices are paid, after they are issued and before now."""
        events = []
        for invoice in invoices:
            available = self.now() - invoice.issued_at
            if self.rng.random() >= PAID_RATIO or available < timedelta(hours=1):
                continue
            delay = min(available, timedelta(days=25))
            paid_at = invoice.issued_at + timedelta(seconds=self.rng.randint(3600, int(delay.total_seconds())))
            events.append(PaymentReceived(
                event_id=self.new_event_id(),
                timestamp=paid_at,
                payment_id=self.new_fact_id("PAY"),
                invoice_id=invoice.invoice_id,
                contract_id=invoice.contract_id,
                customer_id=invoice.customer_id,
                paid_at=paid_at,
                amount_eur=invoice.amount_eur,
                payment_method=self.rng.choices(list(PaymentMethod), weights=(60, 25, 15))[0],
            ))
        return events

    def contract_terminated(self, contracts: list[Contract]) -> list[ContractTerminated]:
        """One event per sampled terminated contract."""
        events = []
        for contract in contracts:
            terminated_at = _midnight(contract.end_date) + timedelta(hours=self.rng.randint(8, 18))
            events.append(ContractTerminated(
                event_id=self.new_event_id(),
                timestamp=terminated_at,
                contract_id=contract.contract_id,
                customer_id=contract.customer_id,
                terminated_at=terminated_at,
                termination_reason=self.rng.choices(list(TerminationReason), weights=(35, 25, 20, 10, 10))[0],
                tenure_months=_months_between(contract.start_date, contract.end_date),
            ))
        return events

    def outage_reported(self, contracts: list[Contract]) -> list[OutageReported]:
        """Rare: about 3% of the sampled locations, over the last 30 days."""
        events = []
        for contract in contracts:
            if self.rng.random() >= OUTAGE_RATIO:
                continue
            cause = self.rng.choices(list(OutageCause), weights=(40, 35, 25))[0]
            duration_min = self.rng.randint(5, 120) if self.rng.random() < 0.85 else self.rng.randint(121, 720)
            ended_at = self.now() - timedelta(minutes=self.rng.randint(10, 30 * 24 * 60))
            started_at = ended_at - timedelta(minutes=duration_min)
            events.append(OutageReported(
                event_id=self.new_event_id(),
                timestamp=started_at,
                outage_id=self.new_fact_id("OUT"),
                location_id=contract.location_id,
                meter_id=contract.meter_id,
                customer_id=contract.customer_id,
                started_at=started_at,
                ended_at=ended_at,
                duration_min=duration_min,
                outage_cause=cause,
                is_planned=cause == OutageCause.MAINTENANCE,
            ))
        return events

    def measurement(self, count: int) -> list[Measurement]:
        """`count` sensor readings over the last hour, following a daily load curve.

        With inject_anomalies: ~15% negative power (FAULT) and ~15% exact duplicates (same event_id),
        mimicking a faulty sensor and an at-least-once delivery.
        """
        n_duplicates = max(1, int(count * DUPLICATE_RATIO)) if self.inject_anomalies and count > 1 else 0
        n_originals = count - n_duplicates
        n_negatives = min(max(1, int(count * NEGATIVE_RATIO)), n_originals) if self.inject_anomalies else 0
        negative_slots = set(self.rng.sample(range(n_originals), k=n_negatives))

        events = [self._sensor_reading(negative=i in negative_slots) for i in range(n_originals)]
        events += self.rng.choices(events, k=n_duplicates)
        if self.inject_anomalies:
            self.rng.shuffle(events)
        return events

    # ================================================================== dimensions (entities used above)

    def customer_profile(self, contracts: list[Contract]) -> list[CustomerProfile]:
        customer_ids = dict.fromkeys(c.customer_id for c in contracts)
        return [
            CustomerProfile(
                event_id=self.new_event_id(),
                timestamp=self.now(),
                customer_id=customer.customer_id,
                segment=customer.segment,
                region=customer.region,
                city=customer.city,
                created_at=customer.created_at,
            )
            for customer in (self.ref.customers[cid] for cid in customer_ids)
        ]

    def location_details(self, contracts: list[Contract]) -> list[LocationDetails]:
        return [
            LocationDetails(
                event_id=self.new_event_id(),
                timestamp=self.now(),
                location_id=loc.location_id,
                customer_id=loc.customer_id,
                address_line=loc.address_line,
                postal_code=loc.postal_code,
                city=loc.city,
                region=loc.region,
                housing_type=loc.housing_type,
                surface_m2=loc.surface_m2,
            )
            for loc in (self.ref.locations[c.location_id] for c in contracts)
        ]

    def meter_details(self, contracts: list[Contract]) -> list[MeterDetails]:
        return [
            MeterDetails(
                event_id=self.new_event_id(),
                timestamp=self.now(),
                meter_id=meter.meter_id,
                location_id=meter.location_id,
                customer_id=contract.customer_id,
                meter_type=meter.meter_type,
                installed_at=meter.installed_at,
            )
            for contract, meter in ((c, self.ref.meters[c.meter_id]) for c in contracts)
        ]

    def contract_user(self, contracts: list[Contract]) -> list[ContractUser]:
        return [
            ContractUser(
                event_id=self.new_event_id(),
                timestamp=self.now(),
                contract_id=c.contract_id,
                customer_id=c.customer_id,
                meter_id=c.meter_id,
                location_id=c.location_id,
                offer=c.offer,
                subscribed_power_kva=c.subscribed_power_kva,
                start_date=c.start_date,
                end_date=c.end_date,
                status=c.status,
            )
            for c in contracts
        ]

    # ================================================================== shared values

    def _sensor_reading(self, negative: bool) -> Measurement:
        at = self.now() - timedelta(seconds=self.rng.randint(0, 3600))
        sensor_id = self.rng.choice(sorted(SITE_BY_SENSOR))
        # Daily load curve: low at night, peaks around 12h and 19h
        hour = at.hour + at.minute / 60
        load_kw = 12.0 + 30 * math.exp(-((hour - 12) ** 2) / 8) + 45 * math.exp(-((hour - 19) ** 2) / 6)
        power_kw = round(load_kw * self.rng.uniform(0.85, 1.15), 2)
        if negative:
            power_kw = -abs(power_kw)
        voltage_v = round(self.rng.gauss(mu=230.0, sigma=2.5), 1)
        return Measurement(
            event_id=self.new_event_id(),
            timestamp=at,
            sensor_id=sensor_id,
            site_id=SITE_BY_SENSOR[sensor_id],
            measurements=ElectricalReadings(
                power_kw=power_kw,
                energy_kwh=round(self.rng.uniform(1000, 5000), 2),
                voltage_v=voltage_v,
                current_a=round(abs(power_kw) * 1000 / max(voltage_v, 1.0), 1),
                frequency_hz=round(self.rng.gauss(mu=50.0, sigma=0.05), 3),
            ),
            temperature_c=round(self.rng.uniform(25.0, 55.0), 1),
            status=SensorStatus.FAULT if negative else SensorStatus.OK,
        )

    def _daily_reading(self, contract: Contract, day: date) -> tuple[float, float | None, float | None, ReadingType]:
        """(total, peak, offpeak, reading type) of a meter on a day: identical in every call."""
        rng = self.stable_rng(contract.meter_id, day.isoformat())
        location = self.ref.locations[contract.location_id]
        meter = self.ref.meters[contract.meter_id]

        kwh = location.surface_m2 * KWH_PER_M2_PER_DAY[location.housing_type] * SEASON_FACTOR[day.month]
        kwh *= (contract.subscribed_power_kva / 9) ** 0.3 * rng.uniform(0.8, 1.2)
        if self.ref.customers[contract.customer_id].segment == CustomerSegment.RESIDENTIAL:
            kwh = min(max(kwh, RESIDENTIAL_DAILY_KWH[0]), RESIDENTIAL_DAILY_KWH[1])

        reading_type = ReadingType.ESTIMATED if rng.random() < ESTIMATED_RATIO[meter.meter_type] else ReadingType.ACTUAL
        if contract.offer != ContractOffer.PEAK_OFFPEAK:
            return round(kwh, 2), None, None, reading_type
        peak_kwh = round(kwh * rng.uniform(0.55, 0.7), 2)
        offpeak_kwh = round(kwh - peak_kwh, 2)
        return round(peak_kwh + offpeak_kwh, 2), peak_kwh, offpeak_kwh, reading_type
