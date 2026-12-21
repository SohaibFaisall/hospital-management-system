"""JSON wire format for domain events, used by the outbox and the consumers (Phase 2).

Each module registers its own event classes (`register`), so `hms.shared` never imports a
module. Datetimes are restored from the dataclass field types, so a round trip is exact.
"""

import json
import types
import typing
from dataclasses import fields
from datetime import UTC, date, datetime
from typing import Any

from hms.shared.events import DomainEvent

_ENVELOPE = ("event_id", "occurred_at", "actor")

_registry: dict[str, type[DomainEvent]] = {}
_field_types: dict[type[DomainEvent], dict[str, Any]] = {}


class UnknownEventError(Exception):
    """The event name is not registered, so the body cannot be decoded."""


def register(*classes: type[DomainEvent]) -> None:
    for cls in classes:
        existing = _registry.get(cls.__name__)
        if existing is not None and existing is not cls:
            raise ValueError(f"Event name {cls.__name__!r} is already registered")
        _registry[cls.__name__] = cls
        hints = typing.get_type_hints(cls)
        _field_types[cls] = {f.name: hints[f.name] for f in fields(cls)}


def routing_key(service: str, event: DomainEvent) -> str:
    return f"{service}.{event.name}"


def encode(event: DomainEvent) -> bytes:
    body = {
        "event_id": event.event_id,
        "occurred_at": event.occurred_at,
        "actor": event.actor,
        "name": event.name,
        "payload": event.payload(),
    }
    return json.dumps(body, default=_to_json, separators=(",", ":")).encode("utf-8")


def decode(body: bytes) -> DomainEvent:
    data = json.loads(body)
    name = data["name"]
    cls = _registry.get(name)
    if cls is None:
        raise UnknownEventError(name)
    types_by_field = _field_types[cls]
    kwargs: dict[str, Any] = {
        key: _from_json(data["payload"][key], types_by_field[key]) for key in data["payload"]
    }
    for key in _ENVELOPE:
        kwargs[key] = _from_json(data[key], types_by_field[key])
    return cls(**kwargs)


def _to_json(value: Any) -> str:
    if isinstance(value, datetime):
        # Aware values are normalised to UTC; naive values are kept as they are.
        return (value.astimezone(UTC) if value.tzinfo else value).isoformat()
    if isinstance(value, date):
        return value.isoformat()
    raise TypeError(f"Cannot serialise {type(value).__name__} in an event")


def _from_json(value: Any, hint: Any) -> Any:
    if value is None:
        return None
    if typing.get_origin(hint) in (typing.Union, types.UnionType):
        for arm in typing.get_args(hint):
            if arm is not type(None):
                return _from_json(value, arm)
    if hint is datetime:
        return datetime.fromisoformat(value)
    if hint is date:
        return date.fromisoformat(value)
    return value
