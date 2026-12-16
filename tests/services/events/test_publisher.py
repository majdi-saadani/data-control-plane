"""Generic publisher: publishes exactly what it is given, whatever its domain."""

from dataclasses import dataclass
from typing import Any, ClassVar

from app.framework.gateways.aws.kinesis_client import PublishResult
from app.services.events import EnergyEventsGenerator
from app.services.events.publisher import EventPublisher


class RecordingKinesis:
    stream_name = "stream-test"

    def __init__(self) -> None:
        self.calls: list[list[tuple[dict, str]]] = []

    def publish(self, records, partition_key) -> PublishResult:
        self.calls.append([(record, partition_key(record)) for record in records])
        return PublishResult(sent=len(records), failed=0)


@dataclass(frozen=True)
class OrderPlaced:
    """Any object with event_type / partition_key / to_dict can be published."""

    event_type: ClassVar[str] = "shop.order.placed"
    partition_key: ClassVar[str] = "order_id"

    order_id: str
    amount_eur: float

    def to_dict(self) -> dict[str, Any]:
        return {"order_id": self.order_id, "amount_eur": self.amount_eur}


def test_publishes_exactly_the_given_events_in_envelopes():
    kinesis = RecordingKinesis()
    events = [OrderPlaced("ORD-1", 10.0), OrderPlaced("ORD-2", 20.0)]

    report = EventPublisher(kinesis).publish(events, call_id="call-1")

    [published] = kinesis.calls
    assert [record["data"] for record, _ in published] == [e.to_dict() for e in events]
    assert all(record["call_id"] == "call-1" and record["type"] == "shop.order.placed" for record, _ in published)
    assert [key for _, key in published] == ["ORD-1", "ORD-2"]
    assert (report.published, report.sent, report.failed) == (2, 2, 0)
    assert report.published_by_type == {"shop.order.placed": 2}


def test_each_event_type_uses_its_own_partition_key():
    kinesis = RecordingKinesis()
    events = [e for e in EnergyEventsGenerator(seed=1).generate(3)
              if e.event_type in ("energy.measurement", "energy.contract.user")]

    EventPublisher(kinesis).publish(events, call_id="call-2")

    for record, key in kinesis.calls[0]:
        expected_field = "sensor_id" if record["type"] == "energy.measurement" else "contract_id"
        assert key == record["data"][expected_field]


def test_dry_run_and_empty_list_publish_nothing():
    kinesis = RecordingKinesis()
    publisher = EventPublisher(kinesis)

    dry = publisher.publish([OrderPlaced("ORD-1", 1.0)], call_id="c", dry_run=True)
    empty = publisher.publish([], call_id="c")

    assert kinesis.calls == []
    assert (dry.published, dry.sent, dry.dry_run) == (1, 0, True)
    assert (empty.published, empty.sent) == (0, 0)