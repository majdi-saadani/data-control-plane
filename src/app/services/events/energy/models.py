"""Energy event payloads: one Pydantic model per event type (see the event-generator catalogue)."""

from __future__ import annotations

from datetime import date
from enum import StrEnum
from typing import ClassVar

from pydantic import BaseModel, ConfigDict, Field

from app.services.events.base import EventData, UtcDatetime

# ---------------------------------------------------------------- enums


class CustomerSegment(StrEnum):
    RESIDENTIAL = "RESIDENTIAL"
    BUSINESS = "BUSINESS"


class HousingType(StrEnum):
    HOUSE = "HOUSE"
    APARTMENT = "APARTMENT"
    OFFICE = "OFFICE"
    SHOP = "SHOP"


class MeterType(StrEnum):
    SMART = "SMART"
    LEGACY = "LEGACY"


class ContractOffer(StrEnum):
    BASE = "BASE"
    PEAK_OFFPEAK = "PEAK_OFFPEAK"
    DYNAMIC = "DYNAMIC"


class ContractStatus(StrEnum):
    ACTIVE = "ACTIVE"
    TERMINATED = "TERMINATED"


class ReadingType(StrEnum):
    ACTUAL = "ACTUAL"
    ESTIMATED = "ESTIMATED"


class PaymentMethod(StrEnum):
    DIRECT_DEBIT = "DIRECT_DEBIT"
    CARD = "CARD"
    BANK_TRANSFER = "BANK_TRANSFER"


class TerminationReason(StrEnum):
    MOVE = "MOVE"
    PRICE = "PRICE"
    COMPETITOR = "COMPETITOR"
    SERVICE_QUALITY = "SERVICE_QUALITY"
    OTHER = "OTHER"


class OutageCause(StrEnum):
    GRID_FAILURE = "GRID_FAILURE"
    WEATHER = "WEATHER"
    MAINTENANCE = "MAINTENANCE"


class SensorStatus(StrEnum):
    OK = "OK"
    FAULT = "FAULT"


# ---------------------------------------------------------------- dimensions


class CustomerProfile(EventData):
    """A customer (dimension)."""

    event_type: ClassVar[str] = "energy.customer.profile"
    partition_key: ClassVar[str] = "customer_id"

    customer_id: str
    segment: CustomerSegment
    region: str
    city: str
    created_at: UtcDatetime


class LocationDetails(EventData):
    """A supply point: where the electricity is delivered (dimension)."""

    event_type: ClassVar[str] = "energy.location.details"
    partition_key: ClassVar[str] = "location_id"

    location_id: str
    customer_id: str
    address_line: str
    postal_code: str
    city: str
    region: str
    housing_type: HousingType
    surface_m2: int = Field(gt=0)


class MeterDetails(EventData):
    """The meter of a supply point (dimension)."""

    event_type: ClassVar[str] = "energy.meter.details"
    partition_key: ClassVar[str] = "meter_id"

    meter_id: str
    location_id: str
    customer_id: str
    meter_type: MeterType
    installed_at: UtcDatetime


class ContractUser(EventData):
    """A customer's electricity contract (dimension)."""

    event_type: ClassVar[str] = "energy.contract.user"
    partition_key: ClassVar[str] = "contract_id"

    contract_id: str
    customer_id: str
    meter_id: str
    location_id: str
    offer: ContractOffer
    subscribed_power_kva: int = Field(gt=0)
    start_date: date
    end_date: date | None
    status: ContractStatus


# ---------------------------------------------------------------- facts


class UsageConsumption(EventData):
    """Daily reading of a meter."""

    event_type: ClassVar[str] = "energy.usage.consumption"
    partition_key: ClassVar[str] = "meter_id"

    contract_id: str
    customer_id: str
    meter_id: str
    location_id: str
    usage_date: date
    total_kwh: float = Field(ge=0)
    peak_kwh: float | None = Field(ge=0)        # PEAK_OFFPEAK offer only
    offpeak_kwh: float | None = Field(ge=0)     # PEAK_OFFPEAK offer only
    reading_type: ReadingType


class InvoiceIssued(EventData):
    """Monthly invoice of a contract."""

    event_type: ClassVar[str] = "energy.invoice.issued"
    partition_key: ClassVar[str] = "contract_id"

    invoice_id: str
    contract_id: str
    customer_id: str
    billing_month: str = Field(pattern=r"^\d{4}-\d{2}$")
    billed_kwh: float = Field(ge=0)
    amount_excl_tax_eur: float = Field(ge=0)
    tax_eur: float = Field(ge=0)
    amount_eur: float = Field(ge=0)
    issued_at: UtcDatetime
    due_date: date


class PaymentReceived(EventData):
    """Payment of an invoice."""

    event_type: ClassVar[str] = "energy.payment.received"
    partition_key: ClassVar[str] = "contract_id"

    payment_id: str
    invoice_id: str
    contract_id: str
    customer_id: str
    paid_at: UtcDatetime
    amount_eur: float = Field(ge=0)
    payment_method: PaymentMethod


class ContractTerminated(EventData):
    """End of a contract (churn)."""

    event_type: ClassVar[str] = "energy.contract.terminated"
    partition_key: ClassVar[str] = "contract_id"

    contract_id: str
    customer_id: str
    terminated_at: UtcDatetime
    termination_reason: TerminationReason
    tenure_months: int = Field(ge=0)


class OutageReported(EventData):
    """Power outage at a supply point."""

    event_type: ClassVar[str] = "energy.outage.reported"
    partition_key: ClassVar[str] = "location_id"

    outage_id: str
    location_id: str
    meter_id: str
    customer_id: str
    started_at: UtcDatetime
    ended_at: UtcDatetime
    duration_min: int = Field(gt=0)
    outage_cause: OutageCause
    is_planned: bool


class ElectricalReadings(BaseModel):
    """Electrical values of a sensor measurement (nested under `measurements`)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    power_kw: float             # negative = faulty sensor (only with inject_anomalies)
    energy_kwh: float
    voltage_v: float
    current_a: float
    frequency_hz: float


class Measurement(EventData):
    """Real-time reading of a grid sensor: the only type the consumer Lambda stores (hot path).

    The JSON is the historical `energy.measurement` contract: the consumer reads `event_id`,
    `timestamp` and `measurements.power_kw`. Sensors are not linked to customers or contracts.
    """

    event_type: ClassVar[str] = "energy.measurement"
    partition_key: ClassVar[str] = "sensor_id"

    sensor_id: str
    site_id: str
    measurements: ElectricalReadings
    temperature_c: float
    status: SensorStatus


# Publication order: dimensions first, then facts
EVENT_MODELS: tuple[type[EventData], ...] = (
    CustomerProfile,
    LocationDetails,
    MeterDetails,
    ContractUser,
    UsageConsumption,
    InvoiceIssued,
    PaymentReceived,
    ContractTerminated,
    OutageReported,
    Measurement,
)
