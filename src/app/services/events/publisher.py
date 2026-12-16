"""Generic publisher: wraps the events it is given in the envelope and publishes them to Kinesis.

It does not generate anything and knows no domain: any object following
envelope.py::PublishableEvent (every domain EventData model) can be published.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from app.framework.gateways.aws.kinesis_client import KinesisClient
from app.services.events.envelope import PublishableEvent, wrap


@dataclass(frozen=True, slots=True)
class PublishReport:
    stream_name: str
    call_id: str
    published_by_type: dict[str, int]
    published: int          # records handed to the publisher (sent + failed, or all of them in dry run)
    sent: int
    failed: int
    dry_run: bool


class EventPublisher:
    def __init__(self, kinesis: KinesisClient) -> None:
        self._kinesis = kinesis

    def publish(self, events: Sequence[PublishableEvent], call_id: str, dry_run: bool = False) -> PublishReport:
        """Wrap every event as {call_id, type, emitted_at, data} and send it, partitioned by its own key."""
        records = [wrap(event.to_dict(), call_id=call_id, event_type=event.event_type) for event in events]
        key_field_by_type = {event.event_type: event.partition_key for event in events}

        def partition_key(record: dict[str, Any]) -> str:
            return str(record["data"][key_field_by_type[record["type"]]])

        sent = failed = 0
        if records and not dry_run:
            result = self._kinesis.publish(records, partition_key=partition_key)
            sent, failed = result.sent, result.failed

        return PublishReport(
            stream_name=self._kinesis.stream_name,
            call_id=call_id,
            published_by_type=dict(Counter(event.event_type for event in events)),
            published=len(records),
            sent=sent,
            failed=failed,
            dry_run=dry_run,
        )