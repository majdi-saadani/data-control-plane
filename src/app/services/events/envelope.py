"""Event envelope: the wire format published to Kinesis, shared by every domain.

Every record is wrapped as:
    {
      "call_id":    "<id of the API request / Lambda invocation that emitted it>",
      "type":       "<domain>.<entity>.<detail>",   e.g. "energy.contract.user"
      "emitted_at": "2026-11-09T10:00:00.000Z",
      "data":       { ...event.to_dict()... }
    }

`call_id` lets us trace every stored record back to the call that produced it. This module knows no
domain: the domains live in services/events/<domain>/ and can be added or removed independently.
"""

from datetime import datetime, timezone
from typing import Any, ClassVar, Protocol


class PublishableEvent(Protocol):
    """What the generic publisher needs from an event, whatever generated it."""

    event_type: ClassVar[str]       # envelope `type`, e.g. "energy.measurement"
    partition_key: ClassVar[str]    # name of the `data` field used as Kinesis partition key

    def to_dict(self) -> dict[str, Any]:
        """The envelope's `data` (JSON-serializable)."""
        ...


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def wrap(data: dict[str, Any], call_id: str, event_type: str) -> dict[str, Any]:
    return {
        "call_id": call_id,
        "type": event_type,
        "emitted_at": utc_now_iso(),
        "data": data,
    }
