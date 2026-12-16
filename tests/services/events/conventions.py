"""Shared checks of the naming conventions of event payloads (event-generator skill, section 3)."""

import re
import types
import typing
from enum import StrEnum

from app.services.events.base import EventData

SNAKE_CASE = re.compile(r"[a-z][a-z0-9]*(_[a-z0-9]+)*")
UPPER_SNAKE_CASE = re.compile(r"[A-Z][A-Z0-9]*(_[A-Z0-9]+)*")
ISO_UTC = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z")
ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
UNIT_SUFFIXES = ("_kwh", "_kva", "_eur", "_min", "_km", "_kmh", "_m2", "_months", "_count", "_c")
# Historical two-part type, kept as is because the consumer Lambda and its tables depend on it
LEGACY_TYPES = {"energy.measurement"}
NUMERIC_WITHOUT_UNIT = {"latitude", "longitude", "seat_capacity"}


def _enum_class(annotation) -> type[StrEnum] | None:
    """The StrEnum of a field annotation (`X` or `X | None`), if any."""
    candidates = typing.get_args(annotation) if isinstance(annotation, types.UnionType) else (annotation,)
    return next((c for c in candidates if isinstance(c, type) and issubclass(c, StrEnum)), None)


def assert_follows_conventions(event: EventData) -> None:
    model = type(event)
    assert re.fullmatch(r"[a-z]+(\.[a-z]+){2}", model.event_type) or model.event_type in LEGACY_TYPES, \
        model.event_type
    assert model.__name__ == "".join(part.capitalize() for part in model.event_type.split(".")[1:])

    data = event.model_dump(mode="json")
    for field, value in data.items():
        where = f"{model.event_type}.{field}={value!r}"
        assert SNAKE_CASE.fullmatch(field), where
        enum_class = _enum_class(model.model_fields[field].annotation)
        if enum_class is not None:
            assert all(UPPER_SNAKE_CASE.fullmatch(member.value) for member in enum_class), where
        if value is None:
            continue
        if field.endswith("_id"):
            assert isinstance(value, str) and value, where
        if field.endswith("_at") or field == "timestamp":
            assert ISO_UTC.fullmatch(value), where
        if field.endswith("_date"):
            assert ISO_DATE.fullmatch(value), where
        if isinstance(value, bool):
            assert field.startswith("is_"), where
        elif isinstance(value, (int, float)):
            assert field.endswith(UNIT_SUFFIXES) or field in NUMERIC_WITHOUT_UNIT, where
